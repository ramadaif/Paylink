import httpx
import pytest
from fastapi.testclient import TestClient

from app.billers.adapters.base import BillerPayResult, BillerResultStatus
from app.billers.adapters.electroco import ElectroCoAdapter
from app.billers.factory import BillerAdapterFactory, BillerConfig
from app.billers.store import reset_catalog_store
from app.main import app
from app.payments.router import get_biller_factory
from app.payments.store import get_payment_store, reset_payment_store


class _TimeoutTransport(httpx.BaseTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(
            "simulated 12s biller timeout",
            request=request,
        )


def make_timeout_factory() -> BillerAdapterFactory:
    """Factory whose ElectroCo adapter always times out (hard case 2)."""
    factory = BillerAdapterFactory(
        {
            "electroco": BillerConfig(
                name="electroco",
                adapter="electroco",
                base_url="http://electroco-mock",
                timeout_seconds=10.0,
            )
        }
    )

    # Override adapter creation with a factory that uses a timeout transport.
    return factory


class _TimeoutAdapterFactory(BillerAdapterFactory):
    def for_biller(self, name: str):
        if name.lower() == "electroco":
            return ElectroCoAdapter(
                base_url="http://electroco-mock",
                timeout_seconds=10.0,
                transport=_TimeoutTransport(),
            )

        return super().for_biller(name)


class _ConfirmingQueryAdapter(ElectroCoAdapter):
    """Times out on pay(), but confirms on re-query (US-13 scenario 3)."""

    def __init__(self):
        super().__init__(
            base_url="http://electroco-mock",
            timeout_seconds=10.0,
            transport=_TimeoutTransport(),
        )

    def query_payment(self, *, reference: str) -> BillerPayResult:
        return BillerPayResult(
            status=BillerResultStatus.CONFIRMED,
            provider_reference=f"EC-{reference}",
            raw={"status": "paid", "reference": reference},
        )


class _NoAnswerQueryAdapter(ElectroCoAdapter):
    """Times out on pay() and gives no answer on re-query (US-13 scenario 4)."""

    def __init__(self):
        super().__init__(
            base_url="http://electroco-mock",
            timeout_seconds=10.0,
            transport=_TimeoutTransport(),
        )

    def query_payment(self, *, reference: str) -> BillerPayResult:
        return BillerPayResult(
            status=BillerResultStatus.TIMEOUT,
            reason="timeout",
        )


class _ConfirmingQueryFactory(BillerAdapterFactory):
    def for_biller(self, name: str):
        if name.lower() == "electroco":
            return _ConfirmingQueryAdapter()

        return super().for_biller(name)


class _NoAnswerQueryFactory(BillerAdapterFactory):
    def for_biller(self, name: str):
        if name.lower() == "electroco":
            return _NoAnswerQueryAdapter()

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


def pay_payload(reference: str = "PL-HC2-1"):
    return {
        "reference": reference,
        "idempotency_key": f"idem-{reference}",
        "customer_id": 1,
        "biller_name": "ElectroCo",
        "account_ref": "123456",
        "bill_amount": "350.00",
        "fee_amount": "2.50",
    }


def test_timeout_becomes_unknown_money_held_and_customer_told_processing(client):
    """Hard case 2 / US-13 scenario 1: ElectroCo takes 12s (>10s timeout).

    Expected: payment becomes Unknown, money stays held, customer is told it is
    being processed. No automatic refund.
    """
    app.dependency_overrides[get_biller_factory] = lambda: _TimeoutAdapterFactory()

    try:
        res = client.post(
            "/payments/pay-bill",
            json=pay_payload("PL-HC2-1"),
        )

        assert res.status_code == 200
        body = res.json()
        assert body["reference"] == "PL-HC2-1"
        assert body["status"] == "UNKNOWN"
        assert body["held"] is True
        assert "being processed" in body["message"].lower()

        # Re-query schedule: 1, 5, 15 minutes (60, 300, 900 seconds).
        assert body["retry_schedule_seconds"] == [60, 300, 900]

        # Check that the payment was saved as UNKNOWN and remains held.
        store = get_payment_store()
        record = store.get_by_reference("PL-HC2-1")

        assert record is not None
        assert record.status.value == "UNKNOWN"
        assert record.held is True
        assert len(record.retry_tasks) == 3
        assert [
            t.scheduled_for_seconds for t in record.retry_tasks
        ] == [60, 300, 900]
        assert all(t.status == "PENDING" for t in record.retry_tasks)

        # Must never be refunded automatically.
        assert record.status.value != "REFUNDED"

    finally:
        app.dependency_overrides.clear()


def test_unknown_requery_confirms_payment_becomes_completed_and_hold_settled(client):
    """US-13 scenario 3: later re-query shows biller received the payment."""
    app.dependency_overrides[get_biller_factory] = lambda: _ConfirmingQueryFactory()

    try:
        res = client.post(
            "/payments/pay-bill",
            json=pay_payload("PL-HC2-2"),
        )

        assert res.status_code == 200
        assert res.json()["status"] == "UNKNOWN"
        assert res.json()["held"] is True

        # Re-query attempt 1 (after 1 minute): biller confirms.
        res = client.post(
            "/payments/PL-HC2-2/requery",
            json={"attempt_no": 1},
        )

        assert res.status_code == 200
        body = res.json()

        assert body["status"] == "COMPLETED"
        assert body["held"] is False
        assert "completed" in body["message"].lower()

        record = get_payment_store().get_by_reference("PL-HC2-2")

        assert record is not None
        assert record.status.value == "COMPLETED"
        assert record.held is False
        assert record.retry_tasks[0].status == "DONE"
        assert record.retry_tasks[0].result == "CONFIRMED"

    finally:
        app.dependency_overrides.clear()


def test_unknown_stays_unknown_after_three_no_answer_requeries_no_auto_refund(client):
    """US-13 scenario 4: 3 re-queries give no answer, so payment stays Unknown.

    Payment is never refunded automatically.
    """
    app.dependency_overrides[get_biller_factory] = lambda: _NoAnswerQueryFactory()

    try:
        res = client.post(
            "/payments/pay-bill",
            json=pay_payload("PL-HC2-3"),
        )

        assert res.status_code == 200
        assert res.json()["status"] == "UNKNOWN"
        assert res.json()["held"] is True

        for attempt in (1, 2, 3):
            res = client.post(
                "/payments/PL-HC2-3/requery",
                json={"attempt_no": attempt},
            )

            assert res.status_code == 200
            body = res.json()
            assert body["status"] == "UNKNOWN"
            assert body["held"] is True
            assert "being processed" in body["message"].lower()

        record = get_payment_store().get_by_reference("PL-HC2-3")

        assert record is not None
        assert record.status.value == "UNKNOWN"
        assert record.held is True
        assert [t.status for t in record.retry_tasks] == [
            "DONE",
            "DONE",
            "DONE",
        ]
        assert [t.result for t in record.retry_tasks] == [
            "NO_ANSWER",
            "NO_ANSWER",
            "NO_ANSWER",
        ]

        # NEVER auto-refunded.
        assert record.status.value != "REFUNDED"
        assert record.status.value != "FAILED"

    finally:
        app.dependency_overrides.clear()


def test_requery_does_not_override_resolved_payment(client):
    """Safety: once resolved (e.g. confirmed), re-query does not change state."""
    app.dependency_overrides[get_biller_factory] = lambda: _ConfirmingQueryFactory()

    try:
        client.post(
            "/payments/pay-bill",
            json=pay_payload("PL-HC2-4"),
        )

        res = client.post(
            "/payments/PL-HC2-4/requery",
            json={"attempt_no": 1},
        )

        assert res.json()["status"] == "COMPLETED"

        # A late or duplicate re-query must not change the result.
        res = client.post(
            "/payments/PL-HC2-4/requery",
            json={"attempt_no": 2},
        )

        assert res.status_code == 200
        assert res.json()["status"] == "COMPLETED"
        assert res.json()["held"] is False

    finally:
        app.dependency_overrides.clear()
