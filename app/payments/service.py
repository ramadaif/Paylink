from dataclasses import dataclass
from decimal import Decimal

from app.billers.adapters.base import BillerAdapter, BillerResultStatus
from app.fees import config as fees_config

from .models import PaymentRecord, PaymentStatus
from .store import PaymentStore


class PaymentProcessingError(RuntimeError):
    pass


@dataclass
class PayOutcome:
    reference: str
    status: PaymentStatus
    held: bool
    message: str
    retry_schedule_seconds: list[int]


class PaymentService:
    def __init__(self, store: PaymentStore):
        self.store = store

    def pay(
        self,
        *,
        adapter: BillerAdapter,
        reference: str,
        idempotency_key: str,
        customer_id: int,
        biller_name: str,
        account_ref: str,
        bill_amount: Decimal,
        fee_amount: Decimal,
        agent_id: int | None = None,
    ) -> PayOutcome:

        payment = self.store.create_payment(
            reference=reference,
            idempotency_key=idempotency_key,
            customer_id=customer_id,
            biller_name=biller_name,
            account_ref=account_ref,
            bill_amount=bill_amount,
            fee_amount=fee_amount,
            agent_id=agent_id,
        )

        if payment.status != PaymentStatus.INITIATED:
            return self._outcome(payment)

        self.store.hold_funds(reference)
        self.store.mark_sent_to_biller(reference)

        result = adapter.pay(
            reference=reference,
            account_ref=account_ref,
            amount=Decimal(str(bill_amount)),
        )

        if result.status == BillerResultStatus.CONFIRMED:
            payment = self.store.mark_completed(
                reference,
                cause="biller confirmed",
                provider_reference=result.provider_reference,
            )

        elif result.status == BillerResultStatus.REFUSED:
            payment = self.store.mark_failed(
                reference,
                cause="biller refused",
                reason=result.reason or "refused",
                provider_reference=result.provider_reference,
            )

            payment = self.store.mark_refunded(
                reference,
                cause="hold released after biller refusal",
            )

        elif result.status == BillerResultStatus.TIMEOUT:
            payment = self.store.mark_unknown_timeout(
                reference,
                cause=(
                    f"no answer within {fees_config.BILLER_TIMEOUT_SECONDS}s "
                    "timeout (biller took too long)"
                ),
            )

        elif result.status == BillerResultStatus.ACCEPTED:
            payment = self.store.get_by_reference(reference)

            if result.provider_reference:
                payment.provider_reference = result.provider_reference

        else:
            payment = self.store.mark_failed(
                reference,
                cause="biller error",
                reason=result.reason or "error",
            )

            payment = self.store.mark_refunded(
                reference,
                cause="hold released after biller error",
            )

        return self._outcome(payment)

    def requery_unknown_payment(
        self,
        *,
        adapter: BillerAdapter,
        reference: str,
        attempt_no: int,
    ) -> PayOutcome:

        payment = self.store.get_by_reference(reference)

        if payment is None:
            raise PaymentProcessingError("payment not found")

        if payment.status != PaymentStatus.UNKNOWN:
            return self._outcome(payment)

        max_attempts = len(fees_config.REQUERY_SCHEDULE_SECONDS)
        if attempt_no < 1 or attempt_no > max_attempts:
            raise PaymentProcessingError(
                f"re-query attempt must be between 1 and {max_attempts}"
            )

        result = adapter.query_payment(reference=reference)

        if result.status == BillerResultStatus.CONFIRMED:
            self.store.record_requery_result(
                reference,
                attempt_no,
                result="CONFIRMED",
            )

            payment = self.store.mark_completed(
                reference,
                cause=f"re-query attempt {attempt_no}: biller confirmed payment received",
                provider_reference=result.provider_reference,
            )

            return self._outcome(payment)

        if result.status == BillerResultStatus.REFUSED:
            self.store.record_requery_result(
                reference,
                attempt_no,
                result="REFUSED",
            )

            payment = self.store.mark_failed(
                reference,
                cause=f"re-query attempt {attempt_no}: biller confirmed payment not received",
                reason=result.reason or "not_received",
                provider_reference=result.provider_reference,
            )

            payment = self.store.mark_refunded(
                reference,
                cause="hold released after confirmed non-receipt",
            )

            return self._outcome(payment)

        self.store.record_requery_result(
            reference,
            attempt_no,
            result="NO_ANSWER",
        )

        payment = self.store.get_by_reference(reference)

        assert payment is not None

        return self._outcome(payment)

    def get_status(self, reference: str) -> PayOutcome:
        payment = self.store.get_by_reference(reference)

        if payment is None:
            raise PaymentProcessingError("payment not found")

        return self._outcome(payment)

    def _outcome(self, payment: PaymentRecord) -> PayOutcome:
        if payment.status == PaymentStatus.UNKNOWN:
            message = "Payment is being processed. We will confirm the result shortly."

        elif payment.status == PaymentStatus.COMPLETED:
            message = "Payment completed."

        elif payment.status == PaymentStatus.REFUNDED:
            message = "Payment failed and the held amount was released."

        elif payment.status == PaymentStatus.FAILED:
            message = "Payment failed."

        elif payment.status == PaymentStatus.REJECTED:
            message = "Payment rejected."

        else:
            message = f"Payment status: {payment.status.value}"

        retry_schedule = []

        for task in payment.retry_tasks:
            retry_schedule.append(task.scheduled_for_seconds)

        return PayOutcome(
            reference=payment.reference,
            status=payment.status,
            held=payment.held,
            message=message,
            retry_schedule_seconds=retry_schedule,
        )
