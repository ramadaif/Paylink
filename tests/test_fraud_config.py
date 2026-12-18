"""FR-24: fraud limits can be changed by an admin without redeploying."""

import pytest
from fastapi.testclient import TestClient

from app.api import wallet_payments
from app.fees import config as fees_config
from app.main import app

ADMIN = {"X-User-Role": "admin"}
SUPPORT = {"X-User-Role": "support"}


@pytest.fixture(autouse=True)
def fresh_container():
    names = [
        "MIN_SINGLE_PAYMENT",
        "MAX_SINGLE_PAYMENT",
        "DAILY_LIMIT_BASIC",
        "DAILY_LIMIT_VERIFIED",
        "VELOCITY_MAX_PAYMENTS",
        "VELOCITY_WINDOW_SECONDS",
        "VELOCITY_BLOCK_MINUTES",
    ]
    saved = {name: getattr(fees_config, name) for name in names}
    wallet_payments.reset_container()
    yield
    for name, value in saved.items():
        setattr(fees_config, name, value)
    wallet_payments.reset_container()


@pytest.fixture()
def client():
    return TestClient(app)


def test_customer_cannot_read_or_change_fraud_config(client):
    assert client.get("/admin/fraud-config").status_code == 403
    assert client.put("/admin/fraud-config", json={"max_payment": "20000.00"}).status_code == 403


def test_invalid_config_values_are_rejected(client):
    assert client.put(
        "/admin/fraud-config",
        json={"daily_limit_basic": "-1.00"},
        headers=ADMIN,
    ).status_code == 422
    assert client.put(
        "/admin/fraud-config",
        json={"min_payment": "20000.00", "max_payment": "100.00"},
        headers=ADMIN,
    ).status_code == 422
    assert client.put(
        "/admin/fraud-config",
        json={"unknown_field": "1"},
        headers=ADMIN,
    ).status_code == 422


def test_admin_can_change_limit_and_payment_uses_new_value(client):
    changed = client.put(
        "/admin/fraud-config",
        json={"daily_limit_basic": "6000.00"},
        headers=ADMIN,
    )
    assert changed.status_code == 200
    assert changed.json()["daily_limit_basic"] == "6000.00"
    assert client.get("/admin/fraud-config", headers=ADMIN).json()["daily_limit_basic"] == "6000.00"

    acc = client.post("/accounts", json={"email": "sara@example.com"}).json()["id"]
    client.post(f"/wallets/{acc}/topup", json={"amount": "6000.00"})
    paid = client.post(
        "/payments",
        json={
            "account_id": acc,
            "biller_id": "electro",
            "amount": "5500.00",
            "fee": "0.00",
        },
        headers={"Idempotency-Key": "new-limit"},
    )
    assert paid.json()["state"] == "Completed"

    audit = client.get("/support/audit", headers=SUPPORT).json()
    change = next(r for r in audit if r["action"] == "FRAUD_CONFIG_UPDATED")
    assert change["details"]["old"]["daily_limit_basic"] == "5000.00"
    assert change["details"]["new"]["daily_limit_basic"] == "6000.00"
