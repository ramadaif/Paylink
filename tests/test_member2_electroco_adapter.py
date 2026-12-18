from decimal import Decimal

from fastapi.testclient import TestClient

from app.billers.adapters_member2 import ElectroCoAdapter
from app.billers.billers import reset_biller_store
from app.payments.payments import get_payment_store, pay_bill, reset_payment_store
from mocks.electroco.main import app as electroco_app


def setup_function():
    reset_biller_store()
    reset_payment_store()


class _FakeHttpxClient:
    """Small sync wrapper so adapters (which use httpx.Client) can call the FastAPI mock in tests."""

    def __init__(self, test_client: TestClient):
        self._c = test_client

    def post(self, url, json=None, content=None, headers=None):
        return self._c.post(url, json=json, content=content, headers=headers)

    def get(self, url, headers=None):
        return self._c.get(url, headers=headers)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_electroco_adapter_uses_signed_piaster_request(monkeypatch):
    # ElectroCo change request: field names + piasters + signed requests.
    tc = TestClient(electroco_app)

    import httpx

    monkeypatch.setattr(httpx, "Client", lambda timeout=None, transport=None: _FakeHttpxClient(tc))

    adapter = ElectroCoAdapter("http://testserver", timeout=5.0, secret="dev-secret")
    result = adapter.pay("PL-EC-1", "123456", Decimal("352.50"))

    assert result["status"] == "CONFIRMED"
    assert result["provider_reference"] == "EC2-PL-EC-1"

    status = adapter.query("PL-EC-1")
    assert status["status"] == "CONFIRMED"


def test_pay_bill_uses_electroco_adapter(monkeypatch):
    tc = TestClient(electroco_app)

    import httpx

    monkeypatch.setattr(httpx, "Client", lambda timeout=None, transport=None: _FakeHttpxClient(tc))

    store = get_payment_store()
    p = pay_bill(
        store,
        reference="PL-EC-2",
        biller_name="ElectroCo",
        account_ref="123456",
        bill_amount=Decimal("350.00"),
        fee_amount=Decimal("2.50"),
        electroco_url="http://testserver",
        timeout=5.0,
        electroco_secret="dev-secret",
    )

    assert p.status == "COMPLETED"
    assert p.provider_reference == "EC2-PL-EC-2"
    assert p.held is False
