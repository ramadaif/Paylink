from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.billers.adapters.base import BillerPayResult, BillerResultStatus
from app.fees import config
from app.fees.service import calculate_fee
from app.main import app
from app.payments.router import get_biller_factory
from app.payments.store import get_payment_store, reset_payment_store


class ConfirmingAdapter:
    def pay(self, **kwargs):
        return BillerPayResult(status=BillerResultStatus.CONFIRMED)


class Factory:
    def for_biller(self, name):
        return ConfirmingAdapter()


@pytest.fixture
def client():
    reset_payment_store()
    app.dependency_overrides[get_biller_factory] = Factory

    yield TestClient(app)

    app.dependency_overrides.pop(get_biller_factory)


def pay(client, **extra):
    body = {
        "reference": "F1",
        "idempotency_key": "K1",
        "biller_name": "AquaCo",
        "account_ref": "W-1001",
        "bill_amount": "150.00",
        **extra,
    }

    return client.post("/payments/pay-bill", json=body)


def test_fee_is_found_by_biller_name():
    assert calculate_fee("AquaCo", "150.00") == Decimal("2.50")
    assert calculate_fee("TopUpNet", "100.00") == Decimal("1.50")


def test_promotion_applies_to_one_biller_only(monkeypatch):
    monkeypatch.setitem(config.PROMOTION, "biller", "aquaco")
    monkeypatch.setitem(config.PROMOTION, "start", date(2026, 12, 1))
    monkeypatch.setitem(config.PROMOTION, "end", date(2026, 12, 31))

    day = date(2026, 12, 18)

    assert calculate_fee("AquaCo", "150.00", today=day) == Decimal("0.00")
    assert calculate_fee("ElectroCo", "150.00", today=day) == Decimal("2.50")


def test_server_calculates_the_fee_and_ignores_the_client(client):
    response = pay(client, fee_amount="0")
    assert response.status_code == 200

    payment = get_payment_store().get_by_reference("F1")

    assert payment.fee_amount == Decimal("2.50")
    assert payment.total_amount == Decimal("152.50")
    assert payment.commission_amount is None


def test_agent_commission_is_recorded_on_completion(client):
    response = pay(client, agent_id=7)
    assert response.status_code == 200

    payment = get_payment_store().get_by_reference("F1")

    assert payment.agent_id == 7
    assert payment.commission_amount == Decimal("1.00")
