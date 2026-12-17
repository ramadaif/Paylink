from decimal import Decimal

import httpx

from app.billers.adapters.base import BillerResultStatus
from app.billers.adapters.electroco_v2 import ElectroCoV2Adapter, pounds_to_piasters
from app.billers.factory import BillerAdapterFactory, BillerConfig
from mocks.electroco_v2.app import app as electroco_v2_mock

SECRET = "dev-secret"


def make_adapter() -> ElectroCoV2Adapter:
    transport = httpx.ASGITransport(app=electroco_v2_mock)
    return ElectroCoV2Adapter(base_url="http://electroco-v2", timeout_seconds=10.0, secret=SECRET, transport=transport)


def test_pounds_to_piasters():
    assert pounds_to_piasters(Decimal("350.00")) == 35000
    assert pounds_to_piasters(Decimal("2.50")) == 250


def test_v2_inquiry_uses_meter_code_and_piasters():
    adapter = make_adapter()
    result = adapter.inquire("123456")

    assert result.account_ref == "123456"
    assert result.amount_due == Decimal("350.00")  # converted from 35000 piasters


def test_v2_pay_sends_piasters_and_signature_and_confirms():
    adapter = make_adapter()
    result = adapter.pay(reference="PL-V2-1", account_ref="123456", amount=Decimal("350.00"))

    assert result.status == BillerResultStatus.CONFIRMED
    assert result.provider_reference == "EC2-PL-V2-1"


def test_v2_rejects_bad_signature():
    transport = httpx.ASGITransport(app=electroco_v2_mock)
    bad = ElectroCoV2Adapter(base_url="http://electroco-v2", timeout_seconds=10.0, secret="wrong", transport=transport)

    result = bad.pay(reference="PL-V2-2", account_ref="123456", amount=Decimal("350.00"))

    # mock returns 401; adapter treats non-success as refused/error-safe response
    assert result.status in {BillerResultStatus.REFUSED, BillerResultStatus.ERROR}


def test_factory_can_select_electroco_v2():
    factory = BillerAdapterFactory(
        {
            "electroco": BillerConfig(
                name="electroco",
                adapter="electroco_v2",
                base_url="http://electroco-v2:9003",
                timeout_seconds=10.0,
                options={"secret": "dev-secret"},
            )
        }
    )

    adapter = factory.for_biller("ElectroCo")
    assert isinstance(adapter, ElectroCoV2Adapter)
    assert adapter.base_url == "http://electroco-v2:9003"
