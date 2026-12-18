from decimal import Decimal

import httpx

from app.billers.adapters.base import BillerResultStatus
from app.billers.adapters.electroco import ElectroCoAdapter
from app.billers.factory import BillerAdapterFactory, BillerConfig
from mocks.electroco.app import app as electroco_mock_app


def make_adapter(timeout_seconds: float = 10.0) -> ElectroCoAdapter:
    transport = httpx.ASGITransport(app=electroco_mock_app)
    return ElectroCoAdapter(base_url="http://electroco-mock", timeout_seconds=timeout_seconds, transport=transport)


def test_electroco_inquiry_returns_bill_amount():
    adapter = make_adapter()
    result = adapter.inquire("123456")

    assert result.account_ref == "123456"
    assert result.amount_due == Decimal("350.00")
    assert result.currency == "EGP"


def test_electroco_pay_confirmed_immediately():
    adapter = make_adapter()
    result = adapter.pay(reference="PL-1001", account_ref="123456", amount=Decimal("350.00"))

    assert result.status == BillerResultStatus.CONFIRMED
    assert result.provider_reference == "EC-PL-1001"
    assert result.reason is None


def test_electroco_pay_refused_for_unknown_meter():
    adapter = make_adapter()
    result = adapter.pay(reference="PL-1002", account_ref="000000", amount=Decimal("50.00"))

    assert result.status == BillerResultStatus.REFUSED
    assert result.reason == "UNKNOWN_METER"


class _TimeoutTransport(httpx.BaseTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated 12s biller timeout", request=request)


def test_electroco_timeout_returns_timeout_status():
    # Hard case 2: ElectroCo takes 12s to answer; timeout is 10s.
    # The adapter must map a timeout to TIMEOUT so the payment can become Unknown
    # (money stays held, no auto-refund) per US-13.
    adapter = ElectroCoAdapter(
        base_url="http://electroco-mock",
        timeout_seconds=10.0,
        transport=_TimeoutTransport(),
    )

    result = adapter.pay(reference="PL-TIMEOUT-1", account_ref="123456", amount=Decimal("350.00"))

    assert result.status == BillerResultStatus.TIMEOUT
    assert result.reason == "timeout"


def test_factory_returns_electroco_adapter():
    factory = BillerAdapterFactory(
        {
            "electroco": BillerConfig(
                name="electroco",
                adapter="electroco",
                base_url="http://electroco:9001",
                timeout_seconds=10.0,
            )
        }
    )

    adapter = factory.for_biller("ElectroCo")

    assert isinstance(adapter, ElectroCoAdapter)
    assert adapter.base_url == "http://electroco:9001"
    assert adapter.timeout_seconds == 10.0
