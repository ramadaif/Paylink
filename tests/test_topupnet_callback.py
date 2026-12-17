from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.billers.adapters.base import BillerPayResult, BillerResultStatus
from app.billers.factory import BillerAdapterFactory
from app.billers.store import reset_catalog_store
from app.main import app
from app.payments.router import get_biller_factory
from app.payments.store import get_payment_store, reset_payment_store


class _AcceptingTopUpNetAdapter:
    """TopUpNet accepts the payment first; final result comes by callback."""

    def pay(self, *, reference: str, account_ref: str, amount: Decimal) -> BillerPayResult:
        return BillerPayResult(status=BillerResultStatus.ACCEPTED, provider_reference=f"TU-{reference}")

    def inquire(self, account_ref: str):
        raise NotImplementedError

    def query_payment(self, *, reference: str):
        return BillerPayResult(status=BillerResultStatus.TIMEOUT, reason="unknown")


class _TopUpNetFactory(BillerAdapterFactory):
    def for_biller(self, name: str):
        if name.lower() == "topupnet":
            return _AcceptingTopUpNetAdapter()
        return super().for_biller(name)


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


def pay_payload(reference: str = "PL-TU-1"):
    return {
        "reference": reference,
        "idempotency_key": f"idem-{reference}",
        "customer_id": 1,
        "biller_name": "TopUpNet",
        "account_ref": "01000000001",
        "bill_amount": "50.00",
        "fee_amount": "1.00",
    }


def create_sent_payment(client, reference: str = "PL-TU-1"):
    app.dependency_overrides[get_biller_factory] = lambda: _TopUpNetFactory()
    res = client.post("/payments/pay-bill", json=pay_payload(reference))
    assert res.status_code == 200
    body = res.json()
    # TopUpNet accepted => waiting for callback (SENT_TO_BILLER), money still held.
    assert body["status"] == "SENT_TO_BILLER"
    assert body["held"] is True
    return body


def test_success_callback_completes_payment_once(client):
    """US-14 / hard case 6: accepted TopUpNet payment completes on success callback."""
    app.dependency_overrides[get_biller_factory] = lambda: _TopUpNetFactory()
    try:
        create_sent_payment(client, "PL-TU-1")

        res = client.post("/callbacks/topupnet", json={"reference": "PL-TU-1", "status": "success"})
        assert res.status_code == 200
        body = res.json()
        assert body["callback_status"] == "APPLIED"
        assert body["payment_status"] == "COMPLETED"
        assert body["held"] is False

        # Payment is completed.
        payment = get_payment_store().get_by_reference("PL-TU-1")
        assert payment.status.value == "COMPLETED"
        assert payment.held is False

        # Duplicate success callback (hard case 6): ignored, no second charge/change.
        res = client.post("/callbacks/topupnet", json={"reference": "PL-TU-1", "status": "success"})
        assert res.status_code == 200
        body = res.json()
        assert body["callback_status"] == "DUPLICATE_IGNORED"
        assert body["payment_status"] == "COMPLETED"
        assert body["held"] is False

        payment = get_payment_store().get_by_reference("PL-TU-1")
        assert payment.status.value == "COMPLETED"
        assert payment.held is False

        # Only one COMPLETED transition in history (no second completion/charge).
        completed_transitions = [h for h in payment.history if h.to_status.value == "COMPLETED"]
        assert len(completed_transitions) == 1

        logs = get_payment_store().list_callback_logs("PL-TU-1")
        assert [log.status for log in logs] == ["APPLIED", "DUPLICATE_IGNORED"]
    finally:
        app.dependency_overrides.clear()


def test_failed_callback_releases_hold(client):
    """US-14: failed callback => Failed, hold released (refunded)."""
    app.dependency_overrides[get_biller_factory] = lambda: _TopUpNetFactory()
    try:
        create_sent_payment(client, "PL-TU-2")

        res = client.post("/callbacks/topupnet", json={"reference": "PL-TU-2", "status": "failed"})
        assert res.status_code == 200
        body = res.json()
        assert body["callback_status"] == "APPLIED"
        assert body["payment_status"] == "REFUNDED"  # failed then hold released
        assert body["held"] is False

        payment = get_payment_store().get_by_reference("PL-TU-2")
        assert payment.status.value == "REFUNDED"
        assert payment.held is False
    finally:
        app.dependency_overrides.clear()


def test_unknown_reference_callback_is_logged_and_ignored(client):
    """US-14: unknown reference => rejected/logged, no payment changes."""
    res = client.post("/callbacks/topupnet", json={"reference": "PL-DOES-NOT-EXIST", "status": "success"})
    assert res.status_code == 200
    body = res.json()
    assert body["callback_status"] == "UNKNOWN_REFERENCE"
    assert body["payment_status"] is None

    logs = get_payment_store().list_callback_logs("PL-DOES-NOT-EXIST")
    assert len(logs) == 1
    assert logs[0].status == "UNKNOWN_REFERENCE"
