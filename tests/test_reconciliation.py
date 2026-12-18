from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.billers.store import reset_catalog_store
from app.main import app
from app.payments.models import PaymentStatus
from app.payments.store import get_payment_store, reset_payment_store


@pytest.fixture(autouse=True)
def fresh_state():
    reset_catalog_store()
    reset_payment_store()

    yield

    reset_catalog_store()
    reset_payment_store()


@pytest.fixture()
def client():
    return TestClient(app)


def make_payment(
    reference: str,
    biller_name: str,
    status: PaymentStatus,
    *,
    held: bool = False,
    fee: str = "2.50",
    total: str = "352.50",
):
    """Create a payment directly in the store for reconciliation tests."""
    store = get_payment_store()

    payment = store.create_payment(
        reference=reference,
        idempotency_key=f"idem-{reference}",
        customer_id=1,
        biller_name=biller_name,
        account_ref="123456",
        bill_amount=Decimal("350.00"),
        fee_amount=Decimal(fee),
    )

    # Move the payment to the requested status using valid transitions.
    if status == PaymentStatus.INITIATED:
        return payment

    store.hold_funds(reference)

    if status == PaymentStatus.FUNDS_HELD:
        return store.get_by_reference(reference)

    store.mark_sent_to_biller(reference)

    if status == PaymentStatus.SENT_TO_BILLER:
        return store.get_by_reference(reference)

    if status == PaymentStatus.UNKNOWN:
        return store.mark_unknown_timeout(reference)

    if status == PaymentStatus.COMPLETED:
        return store.mark_completed(reference, cause="biller confirmed")

    if status == PaymentStatus.FAILED:
        store.mark_failed(
            reference,
            cause="biller refused",
            reason="refused",
        )

        if held:
            return store.get_by_reference(reference)

        return store.mark_refunded(reference)

    if status == PaymentStatus.REFUNDED:
        store.mark_failed(
            reference,
            cause="biller refused",
            reason="refused",
        )
        return store.mark_refunded(reference)

    return store.get_by_reference(reference)


def test_hard_case_7_biller_paid_but_paylink_failed_is_flagged_no_money_moved(client):
    """Hard case 7 / US-26 scenario 2.

    Settlement lists a payment PayLink has as Failed.
    Flag it for support review without moving money automatically.
    """
    make_payment("PL-HC7-1", "ElectroCo", PaymentStatus.FAILED)

    before = get_payment_store().get_by_reference("PL-HC7-1")
    assert before.status == PaymentStatus.REFUNDED

    # Reset and create a FAILED payment without refunding it.
    reset_payment_store()

    store = get_payment_store()
    store.create_payment(
        reference="PL-HC7-1",
        idempotency_key="idem-PL-HC7-1",
        customer_id=1,
        biller_name="ElectroCo",
        account_ref="123456",
        bill_amount=Decimal("350.00"),
        fee_amount=Decimal("2.50"),
    )

    store.hold_funds("PL-HC7-1")
    store.mark_sent_to_biller("PL-HC7-1")
    store.mark_failed(
        "PL-HC7-1",
        cause="biller refused",
        reason="refused",
    )

    # Leave the payment as FAILED without refunding it.
    res = client.post(
        "/reconciliation/run",
        json={
            "biller_name": "ElectroCo",
            "business_date": "2026-12-16",
            "records": [
                {
                    "reference": "PL-HC7-1",
                    "status": "paid",
                    "amount": "350.00",
                }
            ],
        },
    )

    assert res.status_code == 200
    body = res.json()

    assert body["matched"] == 0
    assert len(body["differences"]) == 1

    diff = body["differences"][0]

    assert diff["reference"] == "PL-HC7-1"
    assert diff["kind"] == "BILLER_PAID_BUT_PAYLINK_FAILED"
    assert diff["paylink_status"] == "FAILED"
    assert diff["settlement_status"] == "paid"

    # No money or payment status should change automatically.
    after = get_payment_store().get_by_reference("PL-HC7-1")
    assert after.status == PaymentStatus.FAILED


def test_reconciliation_everything_matches(client):
    make_payment("PL-R-1", "ElectroCo", PaymentStatus.COMPLETED)
    make_payment("PL-R-2", "ElectroCo", PaymentStatus.COMPLETED)

    res = client.post(
        "/reconciliation/run",
        json={
            "biller_name": "ElectroCo",
            "business_date": "2026-12-16",
            "records": [
                {"reference": "PL-R-1", "status": "paid"},
                {"reference": "PL-R-2", "status": "paid"},
            ],
        },
    )

    assert res.status_code == 200
    body = res.json()

    assert body["matched"] == 2
    assert body["differences"] == []


def test_reconciliation_paylink_completed_missing_at_biller(client):
    make_payment("PL-R-3", "ElectroCo", PaymentStatus.COMPLETED)

    res = client.post(
        "/reconciliation/run",
        json={
            "biller_name": "ElectroCo",
            "business_date": "2026-12-16",
            "records": [],
        },
    )

    assert res.status_code == 200
    body = res.json()

    assert len(body["differences"]) == 1

    diff = body["differences"][0]

    assert diff["kind"] == "PAYLINK_COMPLETED_MISSING_AT_BILLER"
    assert diff["reference"] == "PL-R-3"


def test_reconciliation_resolves_unknown_based_on_settlement(client):
    # Unknown + present in settlement = Completed.
    make_payment("PL-U-1", "ElectroCo", PaymentStatus.UNKNOWN)

    # Unknown + missing from settlement = Failed/Refunded.
    make_payment("PL-U-2", "ElectroCo", PaymentStatus.UNKNOWN)

    res = client.post(
        "/reconciliation/run",
        json={
            "biller_name": "ElectroCo",
            "business_date": "2026-12-16",
            "records": [
                {"reference": "PL-U-1", "status": "paid"}
            ],
        },
    )

    assert res.status_code == 200
    body = res.json()

    p1 = get_payment_store().get_by_reference("PL-U-1")
    p2 = get_payment_store().get_by_reference("PL-U-2")

    assert p1.status == PaymentStatus.COMPLETED
    assert p1.held is False

    assert p2.status == PaymentStatus.REFUNDED
    assert p2.held is False

    actions = {
        result["reference"]: result["action"]
        for result in body["resolved"]
    }

    assert actions["PL-U-1"] == "UNKNOWN_TO_COMPLETED"
    assert actions["PL-U-2"] == "UNKNOWN_TO_FAILED_REFUNDED"


def test_reconciliation_invalid_file_returns_error_and_makes_no_changes(client):
    make_payment("PL-U-3", "ElectroCo", PaymentStatus.UNKNOWN)

    # Missing reference means the settlement file is invalid.
    res = client.post(
        "/reconciliation/run",
        json={
            "biller_name": "ElectroCo",
            "business_date": "2026-12-16",
            "records": [{"status": "paid"}],
        },
    )

    assert res.status_code == 400
    assert "reference" in res.json()["detail"].lower()

    # The payment should remain unchanged.
    p = get_payment_store().get_by_reference("PL-U-3")

    assert p.status == PaymentStatus.UNKNOWN
    assert p.held is True


def test_daily_totals(client):
    # Create completed and failed payments for today.
    make_payment(
        "PL-D-1",
        "ElectroCo",
        PaymentStatus.COMPLETED,
        fee="2.50",
        total="352.50",
    )
    make_payment(
        "PL-D-2",
        "ElectroCo",
        PaymentStatus.COMPLETED,
        fee="2.50",
        total="352.50",
    )
    make_payment(
        "PL-D-3",
        "ElectroCo",
        PaymentStatus.COMPLETED,
        fee="2.50",
        total="352.50",
    )
    make_payment("PL-D-4", "TopUpNet", PaymentStatus.FAILED)

    today = (
        get_payment_store()
        .get_by_reference("PL-D-1")
        .created_at.date()
        .isoformat()
    )

    res = client.get(f"/reports/daily-totals?date={today}")

    assert res.status_code == 200
    body = res.json()

    assert body["date"] == today
    assert body["payments_count"] == 3
    assert Decimal(body["payments_value"]) == Decimal("1057.50")
    assert Decimal(body["fees_earned"]) == Decimal("7.50")
    assert body["failures_count"] == 1
    assert body["failures_by_biller"].get("TopUpNet") == 1


def test_daily_totals_empty_day(client):
    res = client.get("/reports/daily-totals?date=2000-01-01")

    assert res.status_code == 200
    body = res.json()

    assert body["payments_count"] == 0
    assert body["payments_value"] == "0.00"
    assert body["fees_earned"] == "0.00"
    assert body["failures_count"] == 0
    assert body["failures_by_biller"] == {}
