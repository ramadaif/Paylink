from decimal import Decimal

from fastapi.testclient import TestClient

from app.api import wallet_payments
from app.commissions import calculate_commission
from app.main import app
from app.payments.wallet_service import PAID, REFUSED, BillerResult, PaymentService
from app.wallet.accounts import AccountService
from app.wallet.service import COMMISSION, WalletService


class FakeBiller:
    def __init__(self, result=None):
        self.result = result or BillerResult(PAID)

    def pay(self, biller_id, reference, amount):
        return self.result


class FakeNotifier:
    def payment_completed(self, account_id, payment_id):
        pass

    def payment_failed(self, account_id, reason):
        pass


def setup(biller=None, balance="1000.00"):
    accounts = AccountService()
    wallets = WalletService()
    customer = accounts.register("sara@example.com")
    agent = accounts.register("ali@example.com", type="agent")
    cw = wallets.create_wallet(customer.id)
    aw = wallets.create_wallet(agent.id)
    wallets.top_up(cw, Decimal(balance))
    svc = PaymentService(accounts, wallets, biller or FakeBiller(), FakeNotifier())
    return svc, wallets, customer, agent, cw, aw


def pay(svc, customer, cw, aw, *, key="k1", amount="350.00", fee="2.50", agent_id=2):
    return svc.pay(
        account_id=customer.id,
        wallet_id=cw,
        idempotency_key=key,
        biller_id="electroco",
        amount=Decimal(amount),
        fee=Decimal(fee),
        agent_id=agent_id,
        agent_wallet_id=aw,
    )


def test_commission_is_40_percent_of_the_fee():
    assert calculate_commission(Decimal("2.50")) == Decimal("1.00")
    assert calculate_commission(Decimal("1.50")) == Decimal("0.60")
    assert calculate_commission(Decimal("0.00")) == Decimal("0.00")


def test_completed_payment_credits_agent_wallet_with_commission():
    svc, wallets, customer, _agent, cw, aw = setup()
    p = pay(svc, customer, cw, aw)

    assert p.state_name == "Completed"
    assert p.commission_amount == Decimal("1.00")
    # customer paid bill + fee, agent received 40% of the fee
    assert wallets.available(cw) == Decimal("647.50")
    assert wallets.available(aw) == Decimal("1.00")
    entries = [e for e in wallets.entries(aw) if e.type == COMMISSION]
    assert len(entries) == 1
    assert entries[0].available_delta == Decimal("1.00")
    assert entries[0].payment_id == p.id
    assert svc._wallets.audit.records("COMMISSION")[-1].details["wallet_id"] == aw


def test_refused_payment_does_not_pay_commission():
    svc, wallets, customer, _agent, cw, aw = setup(
        biller=FakeBiller(BillerResult(REFUSED, "INVALID_METER"))
    )
    p = pay(svc, customer, cw, aw)

    assert p.state_name == "Refunded"
    assert p.commission_amount is None
    assert wallets.available(aw) == Decimal("0.00")
    assert wallets.available(cw) == Decimal("1000.00")
    assert [e for e in wallets.entries(aw) if e.type == COMMISSION] == []


def test_rejected_payment_does_not_pay_commission():
    svc, wallets, customer, _agent, cw, aw = setup(balance="100.00")
    p = pay(svc, customer, cw, aw)

    assert p.state_name == "Rejected"
    assert p.commission_amount is None
    assert wallets.available(aw) == Decimal("0.00")


def test_duplicate_request_pays_commission_only_once():
    svc, wallets, customer, _agent, cw, aw = setup()
    first = pay(svc, customer, cw, aw, key="same")
    second = pay(svc, customer, cw, aw, key="same")

    assert second.id == first.id
    assert wallets.available(aw) == Decimal("1.00")
    assert len([e for e in wallets.entries(aw) if e.type == COMMISSION]) == 1


def test_payment_without_agent_pays_no_commission():
    svc, wallets, customer, _agent, cw, aw = setup()
    p = svc.pay(
        account_id=customer.id,
        wallet_id=cw,
        idempotency_key="k1",
        biller_id="electroco",
        amount=Decimal("350.00"),
        fee=Decimal("2.50"),
    )

    assert p.state_name == "Completed"
    assert p.commission_amount is None
    assert wallets.available(aw) == Decimal("0.00")


def test_zero_fee_pays_no_commission_entry():
    svc, wallets, customer, _agent, cw, aw = setup()
    p = pay(svc, customer, cw, aw, fee="0.00")

    assert p.state_name == "Completed"
    assert wallets.available(aw) == Decimal("0.00")
    assert [e for e in wallets.entries(aw) if e.type == COMMISSION] == []


def test_api_payment_credits_agent_wallet():
    wallet_payments.reset_container()
    client = TestClient(app)
    agent = client.post(
        "/accounts", json={"email": "ali@example.com", "type": "agent"}
    ).json()
    customer = client.post("/accounts", json={"email": "sara@example.com"}).json()
    client.post(f"/wallets/{customer['id']}/topup", json={"amount": "1000.00"})

    response = client.post(
        "/payments",
        json={
            "account_id": customer["id"],
            "biller_id": "electroco",
            "amount": "350.00",
            "fee": "2.50",
            "agent_id": agent["id"],
            "agent_wallet_id": agent["wallet_id"],
        },
        headers={"Idempotency-Key": "k1"},
    )

    assert response.status_code == 200
    assert response.json()["commission"] == "1.00"
    agent_balance = client.get(f"/wallets/{agent['id']}").json()
    assert agent_balance == {"available": "1.00", "held": "0.00"}
    customer_balance = client.get(f"/wallets/{customer['id']}").json()
    assert customer_balance == {"available": "647.50", "held": "0.00"}
