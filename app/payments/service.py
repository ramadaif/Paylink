from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.billers.adapters.base import BillerAdapter, BillerResultStatus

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
    """Orchestrates a payment against a biller adapter.

    This is the minimum orchestration needed to implement hard case 2 (timeout).
    The rest of the full flow (real fraud checks, real wallet holds/ledger,
    notifications, idempotency persistence) plugs into the same state machine.
    """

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
        # NOTE: in the full system, idempotency/hold/fraud happen before the
        # biller call (see sequence diagram). We model the essential states so
        # the timeout path is correct and testable.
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

        # If we already have a final/known result for this reference, return it.
        if payment.status != PaymentStatus.INITIATED:
            return self._outcome(payment)

        # Funds held before calling the biller (US-12). (Real wallet ledger is
        # owned by the Wallet module; here we record the hold state.)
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
            # Real flow: release hold then move to REFUNDED (see refund sequence).
            payment = self.store.mark_refunded(reference, cause="hold released after biller refusal")
        elif result.status == BillerResultStatus.TIMEOUT:
            # HARD CASE 2 / US-13:
            # - payment becomes Unknown
            # - money stays held (no refund, no charge settlement)
            # - customer is told it is being processed
            # - re-queries scheduled at 1, 5, 15 minutes (max 3)
            payment = self.store.mark_unknown_timeout(
                reference,
                cause="no answer within 10s timeout (biller took too long)",
            )
        elif result.status == BillerResultStatus.ACCEPTED:
            # Async biller (TopUpNet): accepted now, final result comes by callback.
            payment = self.store.get_by_reference(reference)
            if result.provider_reference:
                payment.provider_reference = result.provider_reference
        else:
            # Transport/error: treat as Unknown-safe for now? No - only timeout
            # is defined as Unknown by the brief. We mark failed+refunded as a
            # conservative non-timeout error path.
            payment = self.store.mark_failed(reference, cause="biller error", reason=result.reason or "error")
            payment = self.store.mark_refunded(reference, cause="hold released after biller error")

        return self._outcome(payment)

    def requery_unknown_payment(self, *, adapter: BillerAdapter, reference: str, attempt_no: int) -> PayOutcome:
        """US-13: re-query an Unknown payment (scheduled at +1/+5/+15 min, max 3).

        - If biller confirms: Unknown -> Completed (hold becomes final charge).
        - If biller refuses / confirms not received: Unknown -> Failed -> Refunded.
        - If no answer / timeout / still unknown: record NO_ANSWER and KEEP Unknown.
          Money stays held. No automatic refund.
        """
        payment = self.store.get_by_reference(reference)
        if payment is None:
            raise PaymentProcessingError("payment not found")
        if payment.status != PaymentStatus.UNKNOWN:
            # Idempotent / safe: already resolved (e.g. by callback or reconciliation).
            return self._outcome(payment)

        # Only 3 re-queries allowed.
        if attempt_no < 1 or attempt_no > 3:
            raise PaymentProcessingError("re-query attempt must be between 1 and 3")

        result = adapter.query_payment(reference=reference)

        if result.status == BillerResultStatus.CONFIRMED:
            self.store.record_requery_result(reference, attempt_no, result="CONFIRMED")
            payment = self.store.mark_completed(
                reference,
                cause=f"re-query attempt {attempt_no}: biller confirmed payment received",
                provider_reference=result.provider_reference,
            )
            # hold becomes final charge (wallet settlement owned by Wallet module)
            return self._outcome(payment)

        if result.status == BillerResultStatus.REFUSED:
            # Biller explicitly says not paid / refused / not found.
            self.store.record_requery_result(reference, attempt_no, result="REFUSED")
            payment = self.store.mark_failed(
                reference,
                cause=f"re-query attempt {attempt_no}: biller confirmed payment not received",
                reason=result.reason or "not_received",
                provider_reference=result.provider_reference,
            )
            payment = self.store.mark_refunded(reference, cause="hold released after confirmed non-receipt")
            return self._outcome(payment)

        # TIMEOUT / ERROR / unknown answer => no answer. Keep Unknown, keep hold.
        # IMPORTANT (US-13 scenario 4): never auto-refund on no-answer.
        self.store.record_requery_result(reference, attempt_no, result="NO_ANSWER")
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

        return PayOutcome(
            reference=payment.reference,
            status=payment.status,
            held=payment.held,
            message=message,
            retry_schedule_seconds=[t.scheduled_for_seconds for t in payment.retry_tasks],
        )