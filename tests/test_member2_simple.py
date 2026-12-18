from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.billers.billers import reset_biller_store
from app.billers.billers import router as billers_router
from app.payments.payments import (
    get_payment_store,
    pay_bill,
    reset_payment_store,
)
from app.payments.payments import router as payments_router
from app.reconciliation.reconciliation import router as reconciliation_router
from app.reconciliation.reconciliation import run_reconciliation

# Member 2's standalone implementation is kept alongside the canonical app;
# mount its routers on a dedicated app so both test suites stay independent.
app = FastAPI()
app.include_router(billers_router)
app.include_router(payments_router)
app.include_router(reconciliation_router)


@pytest.fixture(autouse=True)
def fresh():
    reset_biller_store()
    reset_payment_store()
    yield


@pytest.fixture()
def client():
    return TestClient(app)


# ---------- Biller catalog (US-06/07) ----------

def test_list_billers_shows_active_only(client):
    # disable one biller as admin
    r = client.post("/admin/billers/2/disable", headers={"X-User-Role": "admin"})
    assert r.status_code == 200

    r = client.get("/billers")
    assert r.status_code == 200
    names = [b["name"] for b in r.json()]
    assert "AquaCo" not in names
    assert "ElectroCo" in names


def test_get_biller_shows_required_fields(client):
    r = client.get("/billers/1")  # ElectroCo
    assert r.status_code == 200
    data = r.json()
    assert data["name"] == "ElectroCo"
    assert data["services"][0]["required_fields"][0]["name"] == "meter_number"


def test_non_admin_cannot_manage_billers(client):
    r = client.post("/admin/billers", json={"name": "X", "services": []})
    assert r.status_code == 403


# ---------- Hard case 2: timeout -> Unknown ----------

def test_timeout_becomes_unknown_and_money_stays_held(monkeypatch):
    # simulate a real biller timeout deterministically
    store = get_payment_store()
    reset_biller_store()

    import httpx

    class SlowClient:
        def __init__(self, *a, **k):
            pass

        def post(self, *a, **k):
            raise httpx.ReadTimeout("timeout")

        def get(self, *a, **k):
            raise httpx.ReadTimeout("timeout")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(httpx, "Client", SlowClient)

    p = pay_bill(
        store,
        reference="PL-HC2",
        biller_name="ElectroCo",
        account_ref="123456",
        bill_amount=Decimal("350.00"),
        fee_amount=Decimal("2.50"),
        electroco_url="http://electroco-mock:9001",
        timeout=0.01,
    )
    assert p.status == "UNKNOWN"
    assert p.held is True
    assert p.retry_schedule_seconds == [60, 300, 900]
    assert "REFUNDED" not in " ".join(p.history)


# ---------- Hard case 6: duplicate callback ignored ----------

def test_duplicate_callback_ignored(client):
    # create a payment waiting for callback (TopUpNet accepted)
    store = get_payment_store()
    reset_biller_store()

    # directly create SENT_TO_BILLER payment
    p = store.create("PL-HC6", "TopUpNet", "01000000001", Decimal("50.00"), Decimal("1.00"))
    store.set_status(p, "FUNDS_HELD", "held")
    p.held = True
    store.set_status(p, "SENT_TO_BILLER", "sent")

    r = client.post(
        "/callbacks/topupnet",
        json={"reference": "PL-HC6", "status": "success"},
        headers={"X-Callback-Secret": "dev-callback-secret"},
    )
    assert r.status_code == 200
    assert r.json()["callback_status"] == "APPLIED"
    assert r.json()["payment_status"] == "COMPLETED"

    # duplicate
    r = client.post(
        "/callbacks/topupnet",
        json={"reference": "PL-HC6", "status": "success"},
        headers={"X-Callback-Secret": "dev-callback-secret"},
    )
    assert r.status_code == 200
    assert r.json()["callback_status"] == "DUPLICATE_IGNORED"
    assert r.json()["payment_status"] == "COMPLETED"

    p = store.get("PL-HC6")
    assert p.status == "COMPLETED"
    assert len([h for h in p.history if h.startswith("COMPLETED:")]) == 1


# ---------- Hard case 7: reconciliation mismatch ----------

def test_hard_case_7_biller_paid_but_paylink_failed_flagged():
    store = get_payment_store()
    reset_biller_store()
    # Real-ish flow: PayLink marked FAILED then REFUNDED (money stayed held on our side)
    p = store.create("PL-HC7", "ElectroCo", "123456", Decimal("350.00"), Decimal("2.50"))
    store.set_status(p, "FUNDS_HELD", "held")
    p.held = True
    store.set_status(p, "SENT_TO_BILLER", "sent")
    store.set_status(p, "FAILED", "biller refused")
    store.set_status(p, "REFUNDED", "hold released")
    p.held = False

    report = run_reconciliation(store, "ElectroCo", [{"reference": "PL-HC7", "status": "paid"}])

    assert len(report["differences"]) == 1
    diff = report["differences"][0]
    assert diff["kind"] == "BILLER_PAID_BUT_PAYLINK_FAILED"
    # no money/status change automatically
    assert store.get("PL-HC7").status == "REFUNDED"
    assert store.get("PL-HC7").held is False


def test_reconciliation_invalid_file_makes_no_changes():
    store = get_payment_store()
    reset_biller_store()
    p = store.create("PL-X", "ElectroCo", "123456", Decimal("350.00"), Decimal("2.50"))
    store.set_status(p, "FUNDS_HELD", "held")
    p.held = True
    store.set_status(p, "SENT_TO_BILLER", "sent")
    store.set_status(p, "UNKNOWN", "timeout")
    p.held = True

    with pytest.raises(ValueError):
        run_reconciliation(store, "ElectroCo", [{"status": "paid"}])  # missing reference

    # unchanged
    assert store.get("PL-X").status == "UNKNOWN"
    assert store.get("PL-X").held is True

def test_callback_rejects_bad_secret(client):
    store = get_payment_store()
    p = store.create("PL-CB-SEC", "TopUpNet", "01000000001", Decimal("50.00"), Decimal("1.00"))
    store.set_status(p, "FUNDS_HELD", "held")
    p.held = True
    store.set_status(p, "SENT_TO_BILLER", "sent")

    r = client.post("/callbacks/topupnet", json={"reference": "PL-CB-SEC", "status": "success"}, headers={"X-Callback-Secret": "wrong"})
    assert r.status_code == 401
    assert store.get("PL-CB-SEC").status == "SENT_TO_BILLER"


def test_callback_unknown_outcome_is_invalid(client):
    store = get_payment_store()
    p = store.create("PL-CB-BAD", "TopUpNet", "01000000001", Decimal("50.00"), Decimal("1.00"))
    store.set_status(p, "FUNDS_HELD", "held")
    p.held = True
    store.set_status(p, "SENT_TO_BILLER", "sent")

    r = client.post(
        "/callbacks/topupnet",
        json={"reference": "PL-CB-BAD", "status": "maybe"},
        headers={"X-Callback-Secret": "dev-callback-secret"},
    )
    assert r.status_code == 200
    assert r.json()["callback_status"] == "INVALID_OUTCOME"
    assert r.json()["payment_status"] == "SENT_TO_BILLER"


def test_daily_totals_filters_by_date():
    store = get_payment_store()
    reset_biller_store()
    p1 = store.create("PL-D1", "ElectroCo", "123456", Decimal("100.00"), Decimal("1.00"))
    p1.created_at = "2026-05-20"
    store.set_status(p1, "FUNDS_HELD", "held")
    store.set_status(p1, "SENT_TO_BILLER", "sent")
    store.set_status(p1, "COMPLETED", "ok")
    p1.held = False

    p2 = store.create("PL-D2", "ElectroCo", "123456", Decimal("50.00"), Decimal("1.00"))
    p2.created_at = "2026-05-21"
    store.set_status(p2, "FUNDS_HELD", "held")
    store.set_status(p2, "SENT_TO_BILLER", "sent")
    store.set_status(p2, "COMPLETED", "ok")
    p2.held = False

    from app.reconciliation.reconciliation import daily_totals
    report = daily_totals("2026-05-20", store)
    assert report["payments_count"] == 1
    assert report["payments_value"] == "101.00"


def test_pay_bill_api_calculates_fee_server_side(client, monkeypatch):
    # client must NOT provide fee_amount; server calculates it from service type.
    import httpx
    from fastapi.testclient import TestClient

    from mocks.electroco.main import app as electroco_app

    tc = TestClient(electroco_app)

    class _Fake:
        def __init__(self, test_client):
            self._c = test_client

        def post(self, url, json=None, content=None, headers=None):
            return self._c.post(url, json=json, content=content, headers=headers)

        def get(self, url, headers=None):
            return self._c.get(url, headers=headers)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(httpx, "Client", lambda timeout=None, transport=None: _Fake(tc))

    r = client.post("/payments/pay-bill", json={
        "reference": "PL-FEE-1",
        "biller_name": "ElectroCo",
        "account_ref": "123456",
        "bill_amount": "350.00",
    })
    assert r.status_code == 200
    data = r.json()
    # ELECTRICITY fee rule = 2.50 flat
    assert Decimal(str(data['fee_amount'])) == Decimal('2.50')
    assert Decimal(str(data['total_amount'])) == Decimal('352.50')
    assert Decimal(str(data['bill_amount'])) == Decimal('350.00')
