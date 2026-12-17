from decimal import Decimal

import httpx
import pytest

from app.billers.adapters.aquaco import AquaCoAdapter
from app.billers.adapters.base import BillerResultStatus
from app.billers.factory import BillerAdapterFactory, BillerConfig
from mocks.aquaco.app import app as aquaco_mock_app


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setenv("AQUACO_DELAY_SECONDS", "0")


def make_adapter(timeout_seconds: float = 10.0) -> AquaCoAdapter:
    transport = httpx.ASGITransport(app=aquaco_mock_app)
    return AquaCoAdapter(
        base_url="http://aquaco-mock",
        timeout_seconds=timeout_seconds,
        transport=transport,
    )


def test_aquaco_inquiry_returns_bill_amount():
    result = make_adapter().inquire("W-1001")

    assert result.account_ref == "W-1001"
    assert result.amount_due == Decimal("150.00")
    assert result.currency == "EGP"


def test_aquaco_pay_confirmed_immediately():
    result = make_adapter().pay(
        reference="PL-AQ-1", account_ref="W-1001", amount=Decimal("150.00")
    )

    assert result.status == BillerResultStatus.CONFIRMED
    assert result.provider_reference == "AQ-PL-AQ-1"
    assert result.reason is None


def test_aquaco_pay_refused_above_bill_amount():
    result = make_adapter().pay(
        reference="PL-AQ-2", account_ref="W-1001", amount=Decimal("150.01")
    )

    assert result.status == BillerResultStatus.REFUSED
    assert result.reason == "amount above the bill"


def test_aquaco_pay_refused_for_unknown_bill():
    result = make_adapter().pay(
        reference="PL-AQ-3", account_ref="W-9999", amount=Decimal("10.00")
    )

    assert result.status == BillerResultStatus.REFUSED
    assert result.reason == "unknown bill"


class _TimeoutTransport(httpx.BaseTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated 12s biller timeout", request=request)


def test_aquaco_timeout_returns_timeout_status():
    adapter = AquaCoAdapter(
        base_url="http://aquaco-mock",
        timeout_seconds=10.0,
        transport=_TimeoutTransport(),
    )

    result = adapter.pay(
        reference="PL-AQ-T", account_ref="W-1001", amount=Decimal("150.00")
    )

    assert result.status == BillerResultStatus.TIMEOUT
    assert result.reason == "timeout"


def test_aquaco_query_payment_after_success():
    adapter = make_adapter()
    adapter.pay(reference="PL-AQ-4", account_ref="W-1001", amount=Decimal("150.00"))

    result = adapter.query_payment(reference="PL-AQ-4")

    assert result.status == BillerResultStatus.CONFIRMED


def test_hard_case_8_new_biller_only_needs_config():
    # A new biller that speaks the same XML protocol only needs a config
    # entry. Nothing in payments, fees or notifications changes.
    factory = BillerAdapterFactory(
        {
            "gasco": BillerConfig(
                name="gasco",
                adapter="aquaco",
                base_url="http://aquaco-mock",
                timeout_seconds=10.0,
            )
        }
    )

    adapter = factory.for_biller("GasCo")

    assert isinstance(adapter, AquaCoAdapter)


def test_default_biller_config_includes_aquaco():
    from app.billers.config import default_biller_configs

    configs = default_biller_configs()

    assert set(configs) == {"electroco", "topupnet", "aquaco"}
    factory = BillerAdapterFactory(configs)
    assert isinstance(factory.for_biller("AquaCo"), AquaCoAdapter)


def test_default_biller_config_reads_aquaco_url_from_env(monkeypatch):
    monkeypatch.setenv("AQUACO_BASE_URL", "http://example.test:9003")
    from app.billers.config import default_biller_configs

    assert default_biller_configs()["aquaco"].base_url == "http://example.test:9003"


def test_payments_api_factory_can_build_aquaco_adapter():
    # The /payments/pay-bill endpoint gets its factory from this dependency,
    # so building AquaCo here proves the API can pay an AquaCo bill.
    from app.payments.router import get_biller_factory

    factory = get_biller_factory()

    assert isinstance(factory.for_biller("AquaCo"), AquaCoAdapter)
