from decimal import Decimal

from app.billers.adapters.base import BillerPayResult, BillerResultStatus
from app.payments.service import PaymentService
from app.payments.store import PaymentStore


class RecordingAdapter:
    def __init__(self):
        self.amounts = []

    def pay(self, *, reference, account_ref, amount):
        self.amounts.append(amount)

        return BillerPayResult(
            status=BillerResultStatus.CONFIRMED
        )


def test_biller_receives_bill_amount_without_paylink_fee():
    adapter = RecordingAdapter()
    payment_service = PaymentService(PaymentStore())

    payment_service.pay(
        adapter=adapter,
        reference="R1",
        idempotency_key="K1",
        customer_id=1,
        biller_name="AquaCo",
        account_ref="W-1001",
        bill_amount=Decimal("150.00"),
        fee_amount=Decimal("2.50"),
    )

    assert adapter.amounts == [Decimal("150.00")]
