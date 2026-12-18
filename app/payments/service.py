from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

from app.commissions import calculate_commission
from app.fraud.chain import (
    FraudCheck,
    FraudRejected,
    PaymentContext,
    build_default_chain,
)
from app.payments.state import Payment
from app.wallet.accounts import AccountService
from app.wallet.service import InsufficientFunds, WalletService

# نتايج الـ biller
PAID, REFUSED, TIMEOUT = "PAID", "REFUSED", "TIMEOUT"

# الـ payments دي مش بتتحسب في الحد اليومي ولا الـ velocity
INACTIVE_STATES = {"Rejected", "Failed", "Refunded"}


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


class PaymentService:
    def __init__(
        self,
        accounts: AccountService,
        wallets: WalletService,
        biller: BillerGateway,
        notifier: Notifier,
        fraud_chain: FraudCheck | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ):
        self._accounts = accounts
        self._wallets = wallets
        self._biller = biller
        self._notifier = notifier
        self._fraud = fraud_chain or build_default_chain()
        self._clock = clock
        self._payments: dict[str, Payment] = {}
        self._by_key: dict[tuple[int, str], Payment] = {}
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
        # 1) idempotency + تسجيل الـ payment (جوه lock علشان الطلبات المتزامنة)
        with self._lock:
            existing = self._by_key.get((account_id, idempotency_key))
            if existing is not None:
                return existing
            context = self._build_context(account_id, amount)
            payment = Payment(
                f"pay-{self._next_id}",
                amount,
                account_id=account_id,
                wallet_id=wallet_id,
                created_at=self._clock(),
            )
            self._next_id += 1
            payment.agent_id = agent_id
            self._payments[payment.id] = payment
            self._by_key[(account_id, idempotency_key)] = payment

        # 2) fraud checks + hold
        try:
            self._fraud.handle(context)
            self._wallets.hold(wallet_id, payment.id, amount + fee)
        except FraudRejected as e:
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
            payment.biller_confirmed()
            self._wallets.capture(wallet_id, payment.id)
            self._pay_commission(payment, fee, agent_id, agent_wallet_id)
            self._notifier.payment_completed(account_id, payment.id)
        elif result.status == REFUSED:
            payment.biller_refused()
            self._wallets.release(wallet_id, payment.id)
            payment.refund()
            payment.reason = result.reason
            self._notifier.payment_failed(account_id, result.reason or "BILLER_REFUSED")
        else:
            # Unknown: الفلوس تفضل held، ومنرجّعش حاجة تلقائيًا
            payment.timeout()
        return payment

    def _pay_commission(
        self,
        payment: Payment,
        fee: Decimal,
        agent_id: int | None,
        agent_wallet_id: int | None,
    ) -> None:
        """Credit 40% of the fee to the agent's wallet once the payment is final."""
        if agent_wallet_id is None:
            return
        commission = calculate_commission(fee)
        if commission <= 0:
            return
        self._wallets.credit_commission(
            agent_wallet_id, payment.id, commission, agent_id=agent_id
        )
        payment.commission_amount = commission

    def _reject(self, payment: Payment, reason: str) -> Payment:
        payment.reason = reason
        payment.reject()
        self._notifier.payment_failed(payment.account_id, reason)
        return payment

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
        last_minute = sum(1 for p in mine if now - p.created_at <= timedelta(seconds=60))
        return PaymentContext(
            amount=amount,
            account_status=account.status,
            verification_level=account.verification_level,
            spent_today=spent_today,
            payments_last_minute=last_minute,
        )