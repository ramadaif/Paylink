from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api import wallet_payments
from app.billers.config import default_biller_configs
from app.fees import config as fees_config
from app.main import app
from app.notifications.service import ProviderError, send_with_retry
from app.payments.store import PaymentStore
from app.payments.wallet_service import (
    PAID,
    TIMEOUT,
    BillerResult,
    PaymentService,
)
from app.wallet.accounts import AccountService
from app.wallet.service import WalletService

ADMIN = {"X-User-Role": "admin"}
SUPPORT = {"X-User-Role": "support"}

CONFIG_NAMES = [
    "FIXED_FEE",
    "TOPUP_RATE",
    "TOPUP_MIN",
    "INTERNET_THRESHOLD",
    "INTERNET_LOW",
    "INTERNET_HIGH",
    "COMMISSION_RATE",
    "DAILY_LIMIT_BASIC",
    "DAILY_LIMIT_VERIFIED",
    "MIN_SINGLE_PAYMENT",
    "MAX_SINGLE_PAYMENT",
    "VELOCITY_MAX_PAYMENTS",
    "VELOCITY_WINDOW_SECONDS",
    "VELOCITY_BLOCK_MINUTES",
    "BILLER_TIMEOUT_SECONDS",
    "REQUERY_SCHEDULE_SECONDS",
    "NOTIFICATION_MAX_RETRIES",
]


@pytest.fixture(autouse=True)
def restore_runtime_config():
    saved = {name: getattr(fees_config, name) for name in CONFIG_NAMES}
    saved_promotion = dict(fees_config.PROMOTION)
    wallet_payments.reset_container()
    yield
    for name, value in saved.items():
        setattr(fees_config, name, value)
    fees_config.PROMOTION.clear()
    fees_config.PROMOTION.update(saved_promotion)
    wallet_payments.reset_container()


@pytest.fixture()
def client():
    return TestClient(app)


def new_account(client, topup="1000.00", type="customer"):
    acc = client.post("/accounts", json={"email": "sara@example.com", "type": type}).json()
    if topup:
        client.post(f"/wallets/{acc['id']}/topup", json={"amount": topup})
    return acc


def pay(client, account_id, *, key="k1", biller="electro", amount="350.00", **extra):
    body = {
        "account_id": account_id,
        "biller_id": biller,
        "amount": amount,
        **extra,
    }
    return client.post("/payments", json=body, headers={"Idempotency-Key": key})


class FakeBiller:
    def __init__(self, result=None):
        self.result = result or BillerResult(PAID)

    def pay(self, biller_id, reference, amount):
        return self.result

    def query(self, reference):
        return {"status": "NO_ANSWER"}


class FakeNotifier:
    def payment_completed(self, account_id, payment_id):
        pass

    def payment_failed(self, account_id, reason):
        pass


class FailingProvider:
    name = "sms"

    def __init__(self, failures):
        self.failures = failures
        self.calls = 0

    def send(self, recipient, message):
        self.calls += 1
        if self.calls <= self.failures:
            raise ProviderError("provider down")


def test_wallet_payment_ignores_client_supplied_fee(client):
    acc = new_account(client)

    response = pay(client, acc["id"], key="fee-zero", fee="0.00")

    assert response.status_code == 200
    assert response.json()["state"] == "Completed"
    assert client.get(f"/wallets/{acc['id']}").json() == {
        "available": "647.50",
        "held": "0.00",
    }
    payment = wallet_payments.get_container().payments.get(response.json()["id"])
    assert payment.fee == Decimal("2.50")

    other = new_account(client)
    response = pay(client, other["id"], key="fee-high", fee="999.00")
    assert response.json()["state"] == "Completed"
    assert client.get(f"/wallets/{other['id']}").json()["available"] == "647.50"
    assert wallet_payments.get_container().payments.get(response.json()["id"]).fee == Decimal("2.50")


def test_wallet_payment_rejects_unknown_biller(client):
    acc = new_account(client)
    response = pay(client, acc["id"], biller="unknown-biller")
    assert response.status_code == 400


def test_wallet_promotion_makes_fee_and_commission_zero(client):
    agent = new_account(client, topup=None, type="agent")
    customer = new_account(client)
    changed = client.patch(
        "/admin/fees-config",
        headers=ADMIN,
        json={
            "promotion_biller": "electro",
            "promotion_start": "2000-01-01",
            "promotion_end": "2100-12-31",
        },
    )
    assert changed.status_code == 200

    response = pay(
        client,
        customer["id"],
        key="promo",
        agent_id=agent["id"],
        agent_wallet_id=agent["wallet_id"],
    )

    assert response.json()["state"] == "Completed"
    assert response.json()["commission"] is None
    assert client.get(f"/wallets/{customer['id']}").json()["available"] == "650.00"
    assert client.get(f"/wallets/{agent['id']}").json()["available"] == "0.00"


def test_admin_commission_rate_applies_to_next_wallet_payment(client):
    agent = new_account(client, topup=None, type="agent")
    customer = new_account(client)
    changed = client.patch(
        "/admin/fees-config",
        headers=ADMIN,
        json={"commission_rate": "0.50"},
    )
    assert changed.status_code == 200

    response = pay(
        client,
        customer["id"],
        key="commission",
        agent_id=agent["id"],
        agent_wallet_id=agent["wallet_id"],
    )

    assert response.status_code == 200
    assert response.json()["commission"] == "1.25"
    assert client.get(f"/wallets/{agent['id']}").json()["available"] == "1.25"


def test_admin_limits_apply_to_next_wallet_payments(client):
    acc = new_account(client)
    changed = client.patch(
        "/admin/fees-config",
        headers=ADMIN,
        json={
            "min_single_payment": "10.00",
            "max_single_payment": "400.00",
            "daily_limit_basic": "400.00",
        },
    )
    assert changed.status_code == 200

    below = pay(client, acc["id"], key="below", amount="7.00")
    assert below.json()["state"] == "Rejected"
    assert below.json()["reason"] == "BELOW_MINIMUM"

    above = pay(client, acc["id"], key="above", amount="500.00")
    assert above.json()["state"] == "Rejected"
    assert above.json()["reason"] == "ABOVE_MAXIMUM"

    first = pay(client, acc["id"], key="first", amount="350.00")
    assert first.json()["state"] == "Completed"

    exceeded = pay(client, acc["id"], key="second", amount="100.00")
    assert exceeded.json()["state"] == "Rejected"
    assert exceeded.json()["reason"] == "DAILY_LIMIT_EXCEEDED"

    fraud_view = client.get("/admin/fraud-config", headers=ADMIN).json()
    assert fraud_view["min_payment"] == "10.00"
    assert fraud_view["daily_limit_basic"] == "400.00"


def test_admin_velocity_settings_apply_to_next_wallet_payment():
    now = [datetime(2026, 12, 18, 10, 0, 0)]
    accounts = AccountService(clock=lambda: now[0])
    wallets = WalletService()
    service = PaymentService(
        accounts,
        wallets,
        FakeBiller(),
        FakeNotifier(),
        clock=lambda: now[0],
    )
    fees_config.VELOCITY_MAX_PAYMENTS = 2
    fees_config.VELOCITY_WINDOW_SECONDS = 30
    fees_config.VELOCITY_BLOCK_MINUTES = 3
    acc = accounts.register("sara@example.com")
    w = wallets.create_wallet(acc.id)
    wallets.top_up(w, Decimal("1000.00"))

    assert service.pay(acc.id, w, "k1", "electro", Decimal("10.00")).state_name == "Completed"
    assert service.pay(acc.id, w, "k2", "electro", Decimal("10.00")).state_name == "Completed"
    rejected = service.pay(acc.id, w, "k3", "electro", Decimal("10.00"))
    assert (rejected.state_name, rejected.reason) == ("Rejected", "VELOCITY_EXCEEDED")
    assert accounts.get(acc.id).block_until == now[0] + timedelta(minutes=3)


def test_admin_requery_schedule_applies_to_wallet_and_flow_a():
    fees_config.REQUERY_SCHEDULE_SECONDS = (30, 90, 180)

    now = datetime(2026, 12, 18, 10, 0, 0)
    accounts = AccountService(clock=lambda: now)
    wallets = WalletService()
    service = PaymentService(
        accounts,
        wallets,
        FakeBiller(BillerResult(TIMEOUT)),
        FakeNotifier(),
        clock=lambda: now,
    )
    acc = accounts.register("sara@example.com")
    w = wallets.create_wallet(acc.id)
    wallets.top_up(w, Decimal("1000.00"))
    payment = service.pay(acc.id, w, "k1", "electro", Decimal("10.00"))
    assert payment.state_name == "Unknown"
    assert service.retry_schedule(payment.id) == [
        now + timedelta(seconds=30),
        now + timedelta(seconds=90),
        now + timedelta(seconds=180),
    ]
    with pytest.raises(ValueError):
        service.requery(payment.id, 4)

    store = PaymentStore()
    store.create_payment(
        reference="R1",
        idempotency_key="K1",
        customer_id=1,
        biller_name="ElectroCo",
        account_ref="W-1",
        bill_amount=Decimal("10.00"),
        fee_amount=Decimal("2.50"),
    )
    store.hold_funds("R1")
    store.mark_sent_to_biller("R1")
    record = store.mark_unknown_timeout("R1")
    assert [task.scheduled_for_seconds for task in record.retry_tasks] == [30, 90, 180]


def test_admin_timeout_and_notification_retries_are_wired():
    fees_config.BILLER_TIMEOUT_SECONDS = 25
    assert default_biller_configs()["electroco"].timeout_seconds == 25.0

    fees_config.NOTIFICATION_MAX_RETRIES = 1
    provider = FailingProvider(failures=1)
    sent = send_with_retry(provider, "sara", "hello")
    assert (sent.status, sent.attempts) == ("sent", 2)

    provider = FailingProvider(failures=5)
    failed = send_with_retry(provider, "sara", "hello")
    assert (failed.status, failed.attempts) == ("undelivered", 2)


def test_fees_config_changes_are_audited_with_old_and_new_values(client):
    changed = client.patch(
        "/admin/fees-config",
        headers=ADMIN,
        json={"fixed_fee": "3.25", "daily_limit_basic": "6000.00"},
    )
    assert changed.status_code == 200

    audit = client.get("/support/audit", headers=SUPPORT).json()
    record = next(r for r in audit if r["action"] == "FEES_CONFIG_UPDATED")
    assert record["actor"] == "admin"
    assert record["reason"]
    assert record["at"]
    assert record["details"]["old"]["fixed_fee"] == "2.50"
    assert record["details"]["old"]["daily_limit_basic"] == "5000.00"
    assert record["details"]["new"]["fixed_fee"] == "3.25"
    assert record["details"]["new"]["daily_limit_basic"] == "6000.00"


def test_flow_a_commission_uses_admin_rate(client):
    changed = client.patch(
        "/admin/fees-config",
        headers=ADMIN,
        json={"commission_rate": "0.50"},
    )
    assert changed.status_code == 200
    quote = client.get("/fees/quote", params={"service": "electricity", "amount": "350.00"})
    assert quote.json()["fee"] == "2.50"
    assert quote.json()["commission"] == "1.25"
