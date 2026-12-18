from __future__ import annotations

from decimal import Decimal
from threading import Lock

from app.fees import config as fees_config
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
    def __init__(self):
        self._lock = Lock()
        self._payments = {}
        self._by_reference = {}
        self._next_id = 1
        self._callback_logs = []

    def _new_id(self):
        payment_id = self._next_id
        self._next_id += 1
        return payment_id

    def _transition(self, payment, to_status, cause):
        allowed = ALLOWED_TRANSITIONS.get(payment.status, set())

        if to_status not in allowed:
            raise InvalidTransitionError(
                f"Cannot transition {payment.status} -> {to_status}"
            )

        change = PaymentStateChange(
            from_status=payment.status,
            to_status=to_status,
            cause=cause,
            changed_at=utcnow(),
        )

        payment.history.append(change)
        payment.status = to_status

        if to_status == PaymentStatus.COMPLETED and payment.agent_id is not None:
            payment.commission_amount = calculate_commission(payment.fee_amount)

        if to_status == PaymentStatus.COMPLETED or to_status == PaymentStatus.REFUNDED:
            if to_status == PaymentStatus.COMPLETED:
                event_status = "Completed"
                reason = ""
            else:
                event_status = "Failed"
                reason = payment.failure_reason or ""

            dispatch_payment_event(
                payment.reference,
                event_status,
                f"customer-{payment.customer_id}",
                reason,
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
                payment_id = self._by_reference[reference]
                return self._payments[payment_id]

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

            change = PaymentStateChange(
                from_status=None,
                to_status=PaymentStatus.INITIATED,
                cause="payment created",
                changed_at=utcnow(),
            )

            payment.history.append(change)

            self._payments[payment.id] = payment
            self._by_reference[reference] = payment.id

            return payment

    def get_by_reference(self, reference: str) -> PaymentRecord | None:
        with self._lock:
            payment_id = self._by_reference.get(reference, -1)
            return self._payments.get(payment_id)

    def hold_funds(self, reference: str) -> PaymentRecord:
        with self._lock:
            payment_id = self._by_reference[reference]
            payment = self._payments[payment_id]

            self._transition(
                payment,
                PaymentStatus.FUNDS_HELD,
                "fraud checks passed and wallet has enough funds",
            )

            payment.held = True
            return payment

    def mark_sent_to_biller(self, reference: str) -> PaymentRecord:
        with self._lock:
            payment_id = self._by_reference[reference]
            payment = self._payments[payment_id]

            self._transition(
                payment,
                PaymentStatus.SENT_TO_BILLER,
                "request sent to biller",
            )

            return payment

    def mark_completed(
        self,
        reference: str,
        *,
        cause: str,
        provider_reference: str | None = None,
    ) -> PaymentRecord:

        with self._lock:
            payment_id = self._by_reference[reference]
            payment = self._payments[payment_id]

            self._transition(payment, PaymentStatus.COMPLETED, cause)

            if provider_reference:
                payment.provider_reference = provider_reference

            payment.held = False
            return payment

    def mark_failed(
        self,
        reference: str,
        *,
        cause: str,
        reason: str | None = None,
        provider_reference: str | None = None,
    ) -> PaymentRecord:

        with self._lock:
            payment_id = self._by_reference[reference]
            payment = self._payments[payment_id]

            self._transition(payment, PaymentStatus.FAILED, cause)

            if reason:
                payment.failure_reason = reason
            else:
                payment.failure_reason = cause

            if provider_reference:
                payment.provider_reference = provider_reference

            return payment

    def mark_refunded(
        self,
        reference: str,
        *,
        cause: str = "hold released to wallet",
    ) -> PaymentRecord:

        with self._lock:
            payment_id = self._by_reference[reference]
            payment = self._payments[payment_id]

            self._transition(payment, PaymentStatus.REFUNDED, cause)

            payment.held = False
            return payment

    def mark_unknown_timeout(
        self,
        reference: str,
        *,
        cause: str = "no answer within 10s timeout",
    ) -> PaymentRecord:

        with self._lock:
            payment_id = self._by_reference[reference]
            payment = self._payments[payment_id]

            self._transition(payment, PaymentStatus.UNKNOWN, cause)

            payment.held = True
            payment.retry_tasks = []

            attempt_no = 1
            with fees_config.LOCK:
                retry_schedule = fees_config.REQUERY_SCHEDULE_SECONDS

            for seconds in retry_schedule:
                task = RetryTask(
                    attempt_no=attempt_no,
                    scheduled_for_seconds=seconds,
                )

                payment.retry_tasks.append(task)
                attempt_no += 1

            return payment

    def record_requery_result(
        self,
        reference: str,
        attempt_no: int,
        *,
        result: str,
    ) -> PaymentRecord:

        with self._lock:
            payment_id = self._by_reference[reference]
            payment = self._payments[payment_id]

            for task in payment.retry_tasks:
                if task.attempt_no == attempt_no:
                    task.status = "DONE"
                    task.result = result
                    break

            return payment

    def apply_biller_callback(
        self,
        reference: str,
        outcome: str,
    ) -> CallbackLog:

        outcome = outcome.strip().lower()

        with self._lock:
            payment_id = self._by_reference.get(reference)

            if payment_id is None:
                log = CallbackLog(
                    reference=reference,
                    outcome=outcome,
                    status="UNKNOWN_REFERENCE",
                    received_at=utcnow(),
                    note="no payment for reference",
                )

                self._callback_logs.append(log)
                return log

            payment = self._payments[payment_id]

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
                self._transition(
                    payment,
                    PaymentStatus.COMPLETED,
                    "biller callback: success",
                )

                payment.held = False

                log = CallbackLog(
                    reference=reference,
                    outcome=outcome,
                    status="APPLIED",
                    received_at=utcnow(),
                    note="completed",
                )

                self._callback_logs.append(log)
                return log

            if outcome == "failed":
                self._transition(
                    payment,
                    PaymentStatus.FAILED,
                    "biller callback: failed",
                )

                payment.failure_reason = "biller reported failure"

                self._transition(
                    payment,
                    PaymentStatus.REFUNDED,
                    "hold released after biller failure",
                )

                payment.held = False

                log = CallbackLog(
                    reference=reference,
                    outcome=outcome,
                    status="APPLIED",
                    received_at=utcnow(),
                    note="failed_and_refunded",
                )

                self._callback_logs.append(log)
                return log

            log = CallbackLog(
                reference=reference,
                outcome=outcome,
                status="DUPLICATE_IGNORED",
                received_at=utcnow(),
                note="unknown outcome",
            )

            self._callback_logs.append(log)
            return log

    def list_callback_logs(
        self,
        reference: str | None = None,
    ) -> list[CallbackLog]:

        with self._lock:
            logs = list(self._callback_logs)

        if reference is None:
            return logs

        matching_logs = []

        for log in logs:
            if log.reference == reference:
                matching_logs.append(log)

        return matching_logs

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
