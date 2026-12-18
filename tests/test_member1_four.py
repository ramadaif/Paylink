"""Tests for the four Member 1 fixes approved in Phase 2."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api import wallet_payments
from app.main import app
from app.payments.wallet_service import PAID, TIMEOUT, BillerResult, PaymentService
from app.wallet.accounts import AccountService
from app.wallet.service import WalletService

SUPPORT = {"X-User-Role": "support"}


class FakeBiller:
    def __init__(self, pay_result=None, query_result=None):
        self.pay_result = pay_result or BillerResult(PAID)
        self.query_result = query_result or {"status": "NO_ANSWER"}

    def pay(self, biller_id, reference, amount):
        return self.pay_result

    def query(self, reference):
        return self.query_result


class FakeNotifier:
    def payment_completed(self, account_id, payment_id):
        pass

    def payment_failed(self, account_id, reason):
        pass


@pytest.fixture(autouse=True)
def fresh_container():
    wallet_payments.reset_container()


@pytest.fixture()
def client():
    return TestClient(app)


def new_account(client, topup="1000.00"):
    acc = client.post("/accounts", json={"email": "sara@example.com"}).json()
    if topup:
        client.post(f"/wallets/{acc['id']}/topup", json={"amount": topup})
    return acc["id"]


def pay(client, acc, *, key="k1", biller="electro", amount="350.00", fee="2.50"):
    return client.post(
        "/payments",
        json={
            "account_id": acc,
            "biller_id": biller,
            "amount": amount,
            "fee": fee,
        },
        headers={"Idempotency-Key": key},
    )


# ---------- 1. Idempotency conflict ----------
def test_same_key_with_different_data_returns_409(client):
    acc = new_account(client)
    first = pay(client, acc, key="same", amount="100.00", fee="0.00")
    assert first.status_code == 200

    conflict = pay(client, acc, key="same", amount="200.00", fee="0.00")
    assert conflict.status_code == 409
    assert client.get(f"/wallets/{acc}").json()["available"] == "897.50"


# ---------- 2. Velocity block expires ----------
def test_velocity_block_blocks_for_ten_minutes_then_expires():
    now = datetime(2026, 12, 18, 10, 0, 0)
    clock = lambda: now
    accounts = AccountService(clock=clock)
    wallets = WalletService()
    service = PaymentService(accounts, wallets, FakeBiller(), FakeNotifier(), clock=clock)
    acc = accounts.register("sara@example.com")
    w = wallets.create_wallet(acc.id)
    wallets.top_up(w, Decimal("1000.00"))

    def do_pay(key):
        return service.pay(acc.id, w, key, "electro", Decimal("10.00"))

    assert [do_pay(f"k{i}").state_name for i in range(5)] == ["Completed"] * 5
    sixth = do_pay("k6")
    assert (sixth.state_name, sixth.reason) == ("Rejected", "VELOCITY_EXCEEDED")
    assert accounts.get(acc.id).status == "blocked"
    assert accounts.get(acc.id).block_until == now + timedelta(minutes=10)
    assert do_pay("k7").reason == "ACCOUNT_BLOCKED"

    now += timedelta(minutes=11)
    assert do_pay("k8").state_name == "Completed"
    assert accounts.get(acc.id).status == "active"


# ---------- 3. Refund request / approval ----------
def test_refund_request_and_approval_credit_the_wallet(client):
    acc = new_account(client)
    payment = pay(client, acc).json()
    assert payment["state"] == "Completed"

    created = client.post(
        "/refund-requests",
        json={"payment_id": payment["id"], "reason": "paid by mistake"},
    )
    assert created.status_code == 201
    assert created.json()["status"] == "PENDING"

    approved = client.post(
        f"/support/refund-requests/{payment['id']}/approve", headers=SUPPORT
    )
    assert approved.json()["status"] == "APPROVED"
    assert client.get(f"/wallets/{acc}").json() == {"available": "1000.00", "held": "0.00"}
    txs = client.get(f"/wallets/{acc}/transactions").json()
    assert [t["type"] for t in txs] == ["TOPUP", "HOLD", "CAPTURE", "REFUND"]
    assert client.get(
        f"/support/payments/{payment['id']}", headers=SUPPORT
    ).json()["state"] == "Completed"
    audit = client.get("/support/audit", headers=SUPPORT).json()
    assert any(r["action"] == "REFUND_APPROVED" for r in audit)


def test_refund_is_rejected_for_non_completed_payment(client):
    acc = new_account(client)
    failed = pay(client, acc, biller="aquaco").json()
    assert failed["state"] == "Refunded"
    r = client.post(
        "/refund-requests", json={"payment_id": failed["id"], "reason": "why"}
    )
    assert r.status_code == 409


# ---------- 4. Unknown resolution ----------
def test_support_can_confirm_unknown_and_capture_hold(client):
    acc = new_account(client)
    unknown = pay(client, acc, biller="slowco").json()
    assert unknown["state"] == "Unknown"
    assert client.get(f"/wallets/{acc}").json()["held"] == "352.50"

    confirmed = client.post(
        f"/support/payments/{unknown['id']}/confirm", headers=SUPPORT
    )
    assert confirmed.json()["state"] == "Completed"
    assert client.get(f"/wallets/{acc}").json() == {"available": "647.50", "held": "0.00"}


def test_support_can_refuse_unknown_and_release_hold(client):
    acc = new_account(client)
    unknown = pay(client, acc, biller="slowco").json()

    refused = client.post(
        f"/support/payments/{unknown['id']}/refuse",
        json={"reason": "not received"},
        headers=SUPPORT,
    )
    assert refused.json()["state"] == "Refunded"
    assert client.get(f"/wallets/{acc}").json() == {"available": "1000.00", "held": "0.00"}


def test_requery_resolves_unknown_and_uses_retry_schedule():
    accounts = AccountService()
    wallets = WalletService()
    service = PaymentService(
        accounts,
        wallets,
        FakeBiller(BillerResult(TIMEOUT), {"status": "CONFIRMED"}),
        FakeNotifier(),
    )
    acc = accounts.register("sara@example.com")
    w = wallets.create_wallet(acc.id)
    wallets.top_up(w, Decimal("1000.00"))
    payment = service.pay(acc.id, w, "k1", "electro", Decimal("350.00"))

    assert payment.state_name == "Unknown"
    assert len(service.retry_schedule(payment.id)) == 3
    assert service.requery(payment.id, 1).state_name == "Completed"
    assert len(service.retry_schedule(payment.id)) == 2
    assert wallets.held(w) == Decimal("0.00")
