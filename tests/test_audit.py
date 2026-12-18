from datetime import datetime
from decimal import Decimal

from fastapi.testclient import TestClient

from app.api import wallet_payments
from app.audit.log import AuditLog
from app.main import app
from app.wallet.accounts import AccountService
from app.wallet.service import WalletService

client = TestClient(app)


def test_every_wallet_movement_creates_an_audit_record():
    audit = AuditLog()
    ws = WalletService(audit)
    w = ws.create_wallet(account_id=1)
    ws.top_up(w, Decimal("1000.00"), actor="account:1", reason="card top-up")
    ws.hold(w, "p1", Decimal("352.50"))
    ws.capture(w, "p1")
    assert len(ws.entries(w)) == len(audit.records()) == 3
    assert [r.action for r in audit.records()] == ["TOPUP", "HOLD", "CAPTURE"]


def test_audit_record_has_who_when_why():
    audit = AuditLog()
    ws = WalletService(audit)
    w = ws.create_wallet(account_id=1)
    ws.top_up(w, Decimal("1000.00"), actor="account:1", reason="card top-up")
    rec = audit.records()[0]
    assert rec.actor == "account:1"
    assert rec.reason == "card top-up"
    assert isinstance(rec.at, datetime)
    assert rec.details["wallet_id"] == w
    assert rec.details["available_delta"] == "1000.00"


def test_release_is_audited_with_its_reason():
    audit = AuditLog()
    ws = WalletService(audit)
    w = ws.create_wallet(account_id=1)
    ws.top_up(w, Decimal("1000.00"))
    ws.hold(w, "p1", Decimal("352.50"))
    ws.release(w, "p1", reason="biller refused")
    last = audit.records()[-1]
    assert last.action == "RELEASE"
    assert last.reason == "biller refused"


def test_account_actions_are_audited():
    audit = AuditLog()
    svc = AccountService(audit)
    acc = svc.register("sara@example.com")
    svc.verify(acc.id, actor="admin")
    svc.block(acc.id, reason="suspicious", actor="support")
    svc.unblock(acc.id, actor="support")
    assert [(r.action, r.actor) for r in audit.records()] == [
        ("ACCOUNT_REGISTERED", "self"),
        ("ACCOUNT_VERIFIED", "admin"),
        ("ACCOUNT_BLOCKED", "support"),
        ("ACCOUNT_UNBLOCKED", "support"),
    ]
    assert audit.records("ACCOUNT_BLOCKED")[0].reason == "suspicious"


def test_audit_log_cannot_be_edited_through_the_returned_list():
    audit = AuditLog()
    audit.record("system", "X", "why")
    audit.records().clear()
    assert len(audit.records()) == 1


def test_api_payment_flow_is_fully_audited():
    wallet_payments.reset_container()
    acc = client.post("/accounts", json={"email": "sara@example.com"}).json()["id"]
    client.post(f"/wallets/{acc}/topup", json={"amount": "1000.00"})
    client.post(
        "/payments",
        json={"account_id": acc, "biller_id": "electro", "amount": "350.00", "fee": "2.50"},
        headers={"Idempotency-Key": "k1"},
    )
    log = client.get("/support/audit", headers={"X-User-Role": "support"}).json()
    money = [r["action"] for r in log if r["action"] in {"TOPUP", "HOLD", "CAPTURE"}]
    assert money == ["TOPUP", "HOLD", "CAPTURE"]
    assert all(r["actor"] and r["reason"] and r["at"] for r in log)