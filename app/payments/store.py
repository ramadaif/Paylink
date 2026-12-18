from __future__ import annotations

from decimal import Decimal
from threading import Lock

from app.fees.service import calculate_commission
from app.notifications.dispatcher import dispatch_payment_event

from .models import (
    ALLOWED_TRANSITIONS,
    CallbackLog,
    PaymentRecord,
    PaymentStateChange,
    PaymentStatus,
    RetryTask,
    utcnow,
)


class InvalidTransitionError(ValueError):
    pass


class PaymentStore:
    """In-memory payment store. Enforces transitions and records history."""

    REQUERY_SCHEDULE_SECONDS = (60, 300, 900)  # +1, +5, +15 minutes

    def __init__(self) -> None:
        self._lock = Lock()
        self._payments: dict[int, PaymentRecord] = {}
        self._by_reference: dict[str, int] = {}
        self._next_id = 1
        self._callback_logs: list[CallbackLog] = []

    def _new_id(self) -> int:
        payment_id = self._next_id
        self._next_id += 1
        return payment_id

    def _transition(self, payment: PaymentRecord, to_status: PaymentStatus, cause: str) -> None:
        allowed = ALLOWED_TRANSITIONS.get(payment.status, set())
        if to_status not in allowed:
            raise InvalidTransitionError(f"Cannot transition {payment.status} -> {to_status}")
        payment.history.append(
            PaymentStateChange(from_status=payment.status, to_status=to_status, cause=cause, changed_at=utcnow())
        )
        payment.status = to_status
        if to_status == PaymentStatus.COMPLETED and payment.agent_id is not None:
            # Recorded only: crediting the agent wallet needs the Wallet module.
            payment.commission_amount = calculate_commission(payment.fee_amount)
        # Every path (pay, re-query, callback, reconciliation) passes through here.
        # A failed payment is announced once, when the hold has been released.
        if to_status in (PaymentStatus.COMPLETED, PaymentStatus.REFUNDED):
            completed = to_status == PaymentStatus.COMPLETED
            dispatch_payment_event(
                payment.reference,
                "Completed" if completed else "Failed",
                f"customer-{payment.customer_id}",
                "" if completed else payment.failure_reason or "",
            )

    def create_payment(
        self,
        *,
        reference: str,
        idempotency_key: str,
        customer_id: int,
        biller_name: str,
        account_ref: str,
        bill_amount: Decimal,
        fee_amount: Decimal,
        agent_id: int | None = None,
    ) -> PaymentRecord:
        with self._lock:
            if reference in self._by_reference:
                return self._payments[self._by_reference[reference]]

            payment = PaymentRecord(
                id=self._new_id(),
                reference=reference,
                idempotency_key=idempotency_key,
                customer_id=customer_id,
                biller_name=biller_name,
                account_ref=account_ref,
                bill_amount=Decimal(str(bill_amount)),
                fee_amount=Decimal(str(fee_amount)),
                total_amount=Decimal(str(bill_amount)) + Decimal(str(fee_amount)),
                status=PaymentStatus.INITIATED,
                agent_id=agent_id,
            )
            payment.history.append(
                PaymentStateChange(from_status=None, to_status=PaymentStatus.INITIATED, cause="payment created", changed_at=utcnow())
            )
            self._payments[payment.id] = payment
            self._by_reference[reference] = payment.id
            return payment

    def get_by_reference(self, reference: str) -> PaymentRecord | None:
        with self._lock:
            return self._payments.get(self._by_reference.get(reference, -1))

    def hold_funds(self, reference: str) -> PaymentRecord:
        with self._lock:
            payment = self._payments[self._by_reference[reference]]
            self._transition(payment, PaymentStatus.FUNDS_HELD, "fraud checks passed and wallet has enough funds")
            payment.held = True
            return payment

    def mark_sent_to_biller(self, reference: str) -> PaymentRecord:
        with self._lock:
            payment = self._payments[self._by_reference[reference]]
            self._transition(payment, PaymentStatus.SENT_TO_BILLER, "request sent to biller")
            return payment

    def mark_completed(self, reference: str, *, cause: str, provider_reference: str | None = None) -> PaymentRecord:
        with self._lock:
            payment = self._payments[self._by_reference[reference]]
            self._transition(payment, PaymentStatus.COMPLETED, cause)
            payment.provider_reference = provider_reference or payment.provider_reference
            payment.held = False  # hold becomes final charge
            return payment

    def mark_failed(self, reference: str, *, cause: str, reason: str | None = None, provider_reference: str | None = None) -> PaymentRecord:
        with self._lock:
            payment = self._payments[self._by_reference[reference]]
            self._transition(payment, PaymentStatus.FAILED, cause)
            payment.failure_reason = reason or cause
            payment.provider_reference = provider_reference or payment.provider_reference
            return payment

    def mark_refunded(self, reference: str, *, cause: str = "hold released to wallet") -> PaymentRecord:
        with self._lock:
            payment = self._payments[self._by_reference[reference]]
            self._transition(payment, PaymentStatus.REFUNDED, cause)
            payment.held = False
            return payment

    def mark_unknown_timeout(self, reference: str, *, cause: str = "no answer within 10s timeout") -> PaymentRecord:
        """Hard case 2: timeout -> Unknown, money stays held, schedule 3 re-queries."""
        with self._lock:
            payment = self._payments[self._by_reference[reference]]
            self._transition(payment, PaymentStatus.UNKNOWN, cause)
            payment.held = True  # money stays held
            payment.retry_tasks = [
                RetryTask(attempt_no=i + 1, scheduled_for_seconds=seconds)
                for i, seconds in enumerate(self.REQUERY_SCHEDULE_SECONDS)
            ]
            return payment

    def record_requery_result(self, reference: str, attempt_no: int, *, result: str) -> PaymentRecord:
        with self._lock:
            payment = self._payments[self._by_reference[reference]]
            for task in payment.retry_tasks:
                if task.attempt_no == attempt_no:
                    task.status = "DONE"
                    task.result = result
                    break
            return payment

    # ---- TopUpNet callback (hard case 6 / US-14) ----

    def apply_biller_callback(self, reference: str, outcome: str) -> CallbackLog:
        """Apply callback once. Duplicates/unknown refs are logged and ignored."""
        outcome = outcome.strip().lower()
        with self._lock:
            payment_id = self._by_reference.get(reference)

            # Unknown reference.
            if payment_id is None:
                log = CallbackLog(reference=reference, outcome=outcome, status="UNKNOWN_REFERENCE", received_at=utcnow(),
                                  note="no payment for reference")
                self._callback_logs.append(log)
                return log

            payment = self._payments[payment_id]

            # Duplicate or late callback: do not charge/refund again.
            if payment.status != PaymentStatus.SENT_TO_BILLER:
                log = CallbackLog(
                    reference=reference,
                    outcome=outcome,
                    status="DUPLICATE_IGNORED",
                    received_at=utcnow(),
                    note=f"payment already {payment.status.value}",
                )
                self._callback_logs.append(log)
                return log

            if outcome == "success":
                self._transition(payment, PaymentStatus.COMPLETED, "biller callback: success")
                payment.held = False
                log = CallbackLog(reference=reference, outcome=outcome, status="APPLIED", received_at=utcnow(), note="completed")
                self._callback_logs.append(log)
                return log

            if outcome == "failed":
                self._transition(payment, PaymentStatus.FAILED, "biller callback: failed")
                payment.failure_reason = "biller reported failure"
                self._transition(payment, PaymentStatus.REFUNDED, "hold released after biller failure")
                payment.held = False
                log = CallbackLog(reference=reference, outcome=outcome, status="APPLIED", received_at=utcnow(), note="failed_and_refunded")
                self._callback_logs.append(log)
                return log

            # Bad outcome value - ignore safely.
            log = CallbackLog(reference=reference, outcome=outcome, status="DUPLICATE_IGNORED", received_at=utcnow(),
                              note="unknown outcome")
            self._callback_logs.append(log)
            return log

    def list_callback_logs(self, reference: str | None = None) -> list[CallbackLog]:
        with self._lock:
            logs = list(self._callback_logs)
        if reference is None:
            return logs
        return [log for log in logs if log.reference == reference]

    def list_payments(self) -> list[PaymentRecord]:
        with self._lock:
            return list(self._payments.values())


payment_store = PaymentStore()


def get_payment_store() -> PaymentStore:
    return payment_store


def reset_payment_store() -> PaymentStore:
    global payment_store
    payment_store = PaymentStore()
    return payment_store