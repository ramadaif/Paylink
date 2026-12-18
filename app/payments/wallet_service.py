from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

from app.audit.log import AuditLog
from app.fees import config as fees_config
from app.fees.service import calculate_commission
from app.fraud.chain import (
    FraudCheck,
    FraudRejected,
    PaymentContext,
    build_default_chain,
)
from app.fraud.config import FraudConfigStore
from app.payments.state import Payment
from app.wallet.accounts import AccountService
from app.wallet.service import InsufficientFunds, WalletService

# نتايج الـ biller
PAID, REFUSED, TIMEOUT = "PAID", "REFUSED", "TIMEOUT"

# الـ payments دي مش بتتحسب في الحد اليومي ولا الـ velocity
INACTIVE_STATES = {"Rejected", "Failed", "Refunded"}

# FR-13: re-query an Unknown payment after 1, 5 and 15 minutes (configurable).
# Backwards-compatible snapshot; payments read the live config schedule.
RETRY_DELAYS_SECONDS = fees_config.REQUERY_SCHEDULE_SECONDS


@dataclass(frozen=True)
class BillerResult:
    status: str  # PAID / REFUSED / TIMEOUT
    reason: str | None = None


class BillerGateway(Protocol):
    """زميلك هيعمل adapter حقيقي بالشكل ده لكل biller."""

    def pay(self, biller_id: str, reference: str, amount: Decimal) -> BillerResult: ...


class Notifier(Protocol):
    """الـ Notifications module هيطبّق الشكل ده."""

    def payment_completed(self, account_id: int, payment_id: str) -> None: ...

    def payment_failed(self, account_id: int, reason: str) -> None: ...


@dataclass
class RefundRequest:
    payment_id: str
    reason: str
    requested_by: str
    status: str = "PENDING"  # PENDING / APPROVED / REJECTED
    created_at: datetime | None = None
    decided_by: str | None = None
    decision_reason: str | None = None


class IdempotencyConflict(Exception):
    """Same key used with different payment data."""


class RefundNotAllowed(Exception):
    pass


class PaymentService:
    def __init__(
        self,
        accounts: AccountService,
        wallets: WalletService,
        biller: BillerGateway,
        notifier: Notifier,
        fraud_chain: FraudCheck | None = None,
        clock: Callable[[], datetime] = datetime.now,
        audit: AuditLog | None = None,
        config_store: FraudConfigStore | None = None,
    ):
        self._accounts = accounts
        self._wallets = wallets
        self._biller = biller
        self._notifier = notifier
        self._clock = clock
        self._audit = audit if audit is not None else AuditLog()
        self._config_store = config_store or FraudConfigStore(self._audit)
        self._fraud = fraud_chain  # None => build from current config per payment
        self._payments: dict[str, Payment] = {}
        self._by_key: dict[tuple[int, str], Payment] = {}
        self._fingerprints: dict[tuple[int, str], str] = {}
        self._refunds: dict[str, RefundRequest] = {}
        self._retry_due: dict[str, list[datetime]] = {}
        self._lock = threading.Lock()
        self._next_id = 1

    def get(self, payment_id: str) -> Payment:
        return self._payments[payment_id]

    def pay(
        self,
        account_id: int,
        wallet_id: int,
        idempotency_key: str,
        biller_id: str,
        amount: Decimal,
        fee: Decimal = Decimal("0.00"),
        agent_id: int | None = None,
        agent_wallet_id: int | None = None,
    ) -> Payment:
        fingerprint = f"{biller_id}|{amount}|{fee}|{agent_id}|{agent_wallet_id}"

        # 1) idempotency + تسجيل الـ payment (جوه lock علشان الطلبات المتزامنة)
        with self._lock:
            existing = self._by_key.get((account_id, idempotency_key))
            if existing is not None:
                if self._fingerprints[(account_id, idempotency_key)] != fingerprint:
                    raise IdempotencyConflict("idempotency key was used with different data")
                return existing
            context = self._build_context(account_id, amount)
            payment = Payment(
                f"pay-{self._next_id}",
                amount,
                account_id=account_id,
                wallet_id=wallet_id,
                created_at=self._clock(),
                fee=fee,
            )
            self._next_id += 1
            payment.agent_id = agent_id
            payment.agent_wallet_id = agent_wallet_id
            self._payments[payment.id] = payment
            self._by_key[(account_id, idempotency_key)] = payment
            self._fingerprints[(account_id, idempotency_key)] = fingerprint

        # 2) fraud checks + hold
        try:
            self._fraud_for_request().handle(context)
            self._wallets.hold(wallet_id, payment.id, payment.total)
        except FraudRejected as e:
            if e.reason == "VELOCITY_EXCEEDED":
                self._accounts.block(
                    account_id,
                    e.reason,
                    actor="fraud",
                    duration_minutes=self._config_store.get().velocity_block_minutes,
                )
            return self._reject(payment, e.reason)
        except InsufficientFunds:
            return self._reject(payment, "INSUFFICIENT_FUNDS")
        payment.funds_held()

        # 3) نكلّم الـ biller
        payment.send_to_biller()
        try:
            result = self._biller.pay(biller_id, payment.id, amount)
        except TimeoutError:
            result = BillerResult(TIMEOUT)

        # 4) نتعامل مع النتيجة
        if result.status == PAID:
            return self._complete(payment)
        if result.status == REFUSED:
            return self._fail(payment, result.reason or "BILLER_REFUSED")

        # Unknown: الفلوس تفضل held، ومنرجّعش حاجة تلقائيًا
        payment.timeout()
        with fees_config.LOCK:
            delays = fees_config.REQUERY_SCHEDULE_SECONDS
        self._retry_due[payment.id] = [
            self._clock() + timedelta(seconds=d) for d in delays
        ]
        return payment

    def _complete(self, payment: Payment) -> Payment:
        payment.biller_confirmed()
        self._wallets.capture(payment.wallet_id, payment.id)
        self._pay_commission(payment)
        self._notifier.payment_completed(payment.account_id, payment.id)
        return payment

    def _pay_commission(self, payment: Payment) -> None:
        """Credit 40% of the fee to the agent's wallet once the payment is final."""
        agent_wallet_id = getattr(payment, "agent_wallet_id", None)
        if agent_wallet_id is None:
            return
        commission = calculate_commission(payment.fee)
        if commission <= 0:
            return
        self._wallets.credit_commission(
            agent_wallet_id, payment.id, commission, agent_id=payment.agent_id
        )
        payment.commission_amount = commission

    def _fail(self, payment: Payment, reason: str) -> Payment:
        payment.reason = reason
        payment.biller_refused()
        self._wallets.release(payment.wallet_id, payment.id, reason=reason)
        payment.refund()
        self._notifier.payment_failed(payment.account_id, reason)
        return payment

    # ---------- resolving Unknown (FR-13) ----------
    def confirm(self, payment_id: str) -> Payment:
        return self._complete(self.get(payment_id))

    def refuse(self, payment_id: str, reason: str) -> Payment:
        return self._fail(self.get(payment_id), reason or "BILLER_REFUSED")

    def requery(self, payment_id: str, attempt_no: int) -> Payment:
        with fees_config.LOCK:
            max_attempts = len(fees_config.REQUERY_SCHEDULE_SECONDS)
        if attempt_no < 1 or attempt_no > max_attempts:
            raise ValueError(f"attempt must be 1-{max_attempts}")
        payment = self.get(payment_id)
        if payment.state_name != "Unknown":
            return payment

        result: dict = {"status": "NO_ANSWER"}
        query = getattr(self._biller, "query", None)
        if callable(query):
            result = query(payment.id) or result
        status = str(result.get("status", "NO_ANSWER")).upper()
        self._audit.record(
            "biller",
            "PAYMENT_REQUERY",
            f"attempt {attempt_no}: {status}",
            payment_id=payment.id,
        )
        due = self._retry_due.get(payment.id, [])
        if due:
            due.pop(0)

        if status in {"PAID", "CONFIRMED", "SUCCESS"}:
            return self._complete(payment)
        if status in {"REFUSED", "FAILED", "NOT_FOUND"}:
            return self._fail(payment, result.get("reason") or "BILLER_NOT_FOUND")
        return payment  # still Unknown, still held

    def retry_schedule(self, payment_id: str) -> list[datetime]:
        return list(self._retry_due.get(payment_id, []))

    # ---------- refunds (FR-27 / US-28) ----------
    def get_refund(self, payment_id: str) -> RefundRequest:
        return self._refunds[payment_id]

    def request_refund(self, payment_id: str, reason: str, requested_by: str) -> RefundRequest:
        payment = self.get(payment_id)
        if payment.state_name != "Completed":
            raise RefundNotAllowed("only a Completed payment can be refunded")
        if payment.id in self._refunds:
            raise RefundNotAllowed("a refund request already exists for this payment")
        request = RefundRequest(payment.id, reason, requested_by, created_at=self._clock())
        self._refunds[payment.id] = request
        self._audit.record(requested_by, "REFUND_REQUESTED", reason, payment_id=payment.id)
        return request

    def approve_refund(self, payment_id: str, actor: str = "support") -> RefundRequest:
        request = self.get_refund(payment_id)
        if request.status != "PENDING":
            raise RefundNotAllowed(f"refund request is {request.status}")
        payment = self.get(payment_id)
        if payment.state_name != "Completed":
            raise RefundNotAllowed("payment is no longer Completed")
        self._wallets.refund(
            payment.wallet_id,
            payment.id,
            payment.total,
            actor=actor,
            reason=request.reason,
        )
        request.status = "APPROVED"
        request.decided_by = actor
        self._audit.record(
            actor,
            "REFUND_APPROVED",
            request.reason,
            payment_id=payment.id,
            amount=str(payment.total),
        )
        return request

    def reject_refund(
        self, payment_id: str, actor: str = "support", reason: str = "refund rejected"
    ) -> RefundRequest:
        request = self.get_refund(payment_id)
        if request.status != "PENDING":
            raise RefundNotAllowed(f"refund request is {request.status}")
        request.status = "REJECTED"
        request.decided_by = actor
        request.decision_reason = reason
        self._audit.record(actor, "REFUND_REJECTED", reason, payment_id=payment_id)
        return request

    def _reject(self, payment: Payment, reason: str) -> Payment:
        payment.reason = reason
        payment.reject()
        self._notifier.payment_failed(payment.account_id, reason)
        return payment

    def _fraud_for_request(self) -> FraudCheck:
        # Build from the current config so admin edits apply without redeploy.
        return self._fraud or build_default_chain(self._config_store.get())

    def _build_context(self, account_id: int, amount: Decimal) -> PaymentContext:
        now = self._clock()
        account = self._accounts.get(account_id)
        mine = [
            p for p in self._payments.values()
            if p.account_id == account_id and p.state_name not in INACTIVE_STATES
        ]
        spent_today = sum(
            (p.amount for p in mine if p.created_at.date() == now.date()),
            Decimal("0.00"),
        )
        window = self._config_store.get().velocity_window_seconds
        last_minute = sum(1 for p in mine if now - p.created_at <= timedelta(seconds=window))
        return PaymentContext(
            amount=amount,
            account_status=self._accounts.status_of(account_id),
            verification_level=account.verification_level,
            spent_today=spent_today,
            payments_last_minute=last_minute,
        )
