from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.integrations import aquaco, config, mock_aquaco, registry


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setenv("AQUACO_DELAY_SECONDS", "0")


@pytest.fixture
def client(monkeypatch):
    test_client = TestClient(mock_aquaco.app)

    def post(url, **kwargs):
        kwargs.pop("timeout", None)  # TestClient does not accept a timeout
        return test_client.post(url, **kwargs)

    monkeypatch.setattr(aquaco.httpx, "post", post)
    return test_client


def test_aquaco_adapter_converts_fields_to_paylink_format(client):
    adapter = aquaco.AquaCoAdapter("http://aquaco")
    result = adapter.pay("W-1001", Decimal("150.00"))
    assert result["status"] == "Completed"
    assert result["reference"].startswith("AQ-")
    assert result["message"] == "paid"


def test_aquaco_rejects_amount_above_bill(client):
    adapter = aquaco.AquaCoAdapter("http://aquaco")
    result = adapter.pay("W-1001", Decimal("150.01"))
    assert result["status"] == "Rejected"
    assert result["message"] == "amount above the bill"


def test_aquaco_unknown_bill_fails(client):
    adapter = aquaco.AquaCoAdapter("http://aquaco")
    result = adapter.pay("W-9999", Decimal("50.00"))
    assert result["status"] == "Failed"
    assert result["message"] == "unknown bill"


def test_aquaco_default_delay_is_two_to_four_seconds(monkeypatch):
    monkeypatch.delenv("AQUACO_DELAY_SECONDS")
    seconds = mock_aquaco._delay_seconds()
    assert 2 <= seconds <= 4


def test_hard_case_8_new_biller_needs_only_config_and_integration(
    monkeypatch, client
):
    # A new biller "gas" uses the existing XML protocol: only one config
    # entry is added; nothing in fees, payments or notifications changes.
    monkeypatch.setitem(
        config.BILLERS,
        "gas",
        {"adapter": "aquaco", "base_url": "http://aquaco"},
    )
    result = registry.pay_bill("gas", "W-1001", Decimal("150.00"))
    assert result["status"] == "Completed"
