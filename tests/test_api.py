import pytest
from fastapi.testclient import TestClient

from app.api import wallet_payments
from app.main import app

client = TestClient(app)

SUPPORT = {"X-User-Role": "support"}
ADMIN = {"X-User-Role": "admin"}


@pytest.fixture(autouse=True)
def fresh_state():
    wallet_payments.reset_container()


def new_account(topup="1000.00"):
    acc = client.post("/accounts", json={"email": "sara@example.com"}).json()
    if topup:
        client.post(f"/wallets/{acc['id']}/topup", json={"amount": topup})
    return acc["id"]


def pay(account_id, key="k1", biller="electro", amount="350.00", fee="2.50"):
    return client.post(
        "/payments",
        json={"account_id": account_id, "biller_id": biller, "amount": amount, "fee": fee},
        headers={"Idempotency-Key": key},
    )


def balance(account_id):
    return client.get(f"/wallets/{account_id}").json()


def test_register_creates_basic_active_account_with_empty_wallet():
    r = client.post("/accounts", json={"email": "sara@example.com"})
    assert r.status_code == 201
    body = r.json()
    assert body["verification_level"] == "basic"
    assert body["status"] == "active"
    assert balance(body["id"]) == {"available": "0.00", "held": "0.00"}


def test_topup_updates_balance_and_transactions():
    acc = new_account(topup=None)
    r = client.post(f"/wallets/{acc}/topup", json={"amount": "500.00"})
    assert r.status_code == 200
    assert balance(acc)["available"] == "500.00"
    txs = client.get(f"/wallets/{acc}/transactions").json()
    assert [t["type"] for t in txs] == ["TOPUP"]


def test_verify_account():
    acc = new_account()
    r = client.post(f"/accounts/{acc}/verify", headers=ADMIN)
    assert r.json()["verification_level"] == "verified"


def test_pay_bill_completes_and_charges_amount_plus_fee():
    acc = new_account()
    r = pay(acc)
    assert r.status_code == 200
    assert r.json()["state"] == "Completed"
    assert balance(acc) == {"available": "647.50", "held": "0.00"}


def test_duplicate_idempotency_key_returns_same_payment():
    acc = new_account()
    first = pay(acc, key="same").json()
    second = pay(acc, key="same").json()
    assert second["id"] == first["id"]
    assert balance(acc)["available"] == "647.50"


def test_missing_idempotency_key_is_rejected():
    acc = new_account()
    r = client.post(
        "/payments",
        json={"account_id": acc, "biller_id": "electro", "amount": "350.00"},
    )
    assert r.status_code == 422


def test_biller_refusal_refunds_the_customer():
    acc = new_account()
    r = pay(acc, biller="aquaco").json()
    assert r["state"] == "Refunded"
    assert r["reason"] == "INVALID_ACCOUNT"
    assert balance(acc) == {"available": "1000.00", "held": "0.00"}


def test_biller_timeout_leaves_payment_unknown_and_money_held():
    acc = new_account()
    r = pay(acc, biller="slowco").json()
    assert r["state"] == "Unknown"
    assert balance(acc) == {"available": "647.50", "held": "352.50"}


def test_insufficient_funds_is_rejected():
    acc = new_account(topup="100.00")
    r = pay(acc).json()
    assert r["state"] == "Rejected"
    assert r["reason"] == "INSUFFICIENT_FUNDS"


def test_support_can_block_and_unblock_account():
    acc = new_account()
    client.post(
        f"/support/accounts/{acc}/block", json={"reason": "suspicious"}, headers=SUPPORT
    )
    blocked = pay(acc, key="a").json()
    assert blocked["state"] == "Rejected"
    assert blocked["reason"] == "ACCOUNT_BLOCKED"

    client.post(f"/support/accounts/{acc}/unblock", headers=SUPPORT)
    assert pay(acc, key="b").json()["state"] == "Completed"


def test_support_can_see_full_payment_history():
    acc = new_account()
    payment_id = pay(acc).json()["id"]
    r = client.get(f"/support/payments/{payment_id}", headers=SUPPORT)
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "Completed"
    assert [h["to_state"] for h in body["history"]] == [
        "FundsHeld", "SentToBiller", "Completed",
    ]


def test_unknown_payment_and_account_return_404():
    assert client.get("/support/payments/nope", headers=SUPPORT).status_code == 404
    assert client.get("/wallets/9999").status_code == 404


def test_customer_cannot_use_support_or_admin_endpoints():
    acc = new_account()
    assert client.get("/support/payments/pay-1").status_code == 403
    assert client.get("/support/audit").status_code == 403
    assert client.post(f"/accounts/{acc}/verify").status_code == 403
    assert client.post(
        f"/support/accounts/{acc}/block", json={"reason": "suspicious"}
    ).status_code == 403