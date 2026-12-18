
import pytest
from fastapi.testclient import TestClient

from app.billers.store import reset_catalog_store
from app.main import app


@pytest.fixture(autouse=True)
def fresh_catalog():
    reset_catalog_store()
    yield
    reset_catalog_store()


@pytest.fixture()
def client():
    return TestClient(app)


def test_list_billers_shows_only_active_billers(client):
    # Disable one seeded biller as admin
    res = client.post("/admin/billers/2/disable", headers={"X-User-Role": "admin"})
    assert res.status_code == 200

    res = client.get("/billers")
    assert res.status_code == 200
    data = res.json()

    names = [b["name"] for b in data]
    assert "AquaCo" not in names
    assert "ElectroCo" in names
    assert "TopUpNet" in names
    # every returned biller is active
    assert all(b["active"] is True for b in data)


def test_get_biller_shows_required_fields_and_limits(client):
    # ElectroCo is seeded as biller 1 (ELECTRICITY, meter_number)
    res = client.get("/billers/1")
    assert res.status_code == 200
    body = res.json()

    assert body["name"] == "ElectroCo"
    assert body["active"] is True
    assert len(body["services"]) == 1
    svc = body["services"][0]
    assert svc["service_type"] == "ELECTRICITY"
    assert svc["min_amount"] == "5.00"
    assert svc["max_amount"] == "10000.00"
    assert svc["required_fields"][0]["name"] == "meter_number"

    # Different biller -> different required field (TopUpNet seeded as id 3)
    res = client.get("/billers/3")
    assert res.status_code == 200
    svc = res.json()["services"][0]
    assert svc["service_type"] == "MOBILE_TOPUP"
    assert svc["required_fields"][0]["name"] == "phone_number"


def test_admin_can_add_edit_and_disable_biller(client):
    # Add
    payload = {
        "name": "NetCo",
        "protocol": "BATCH_CSV",
        "active": True,
        "services": [
            {
                "service_type": "INTERNET",
                "required_fields": [
                    {"name": "account_number", "label": "Account number"}
                ],
                "min_amount": "5.00",
                "max_amount": "10000.00",
                "active": True,
            }
        ],
    }
    res = client.post("/admin/billers", json=payload, headers={"X-User-Role": "admin"})
    assert res.status_code == 201
    created = res.json()
    assert created["name"] == "NetCo"
    assert created["active"] is True
    biller_id = created["id"]

    # Edit (change min amount on the service)
    service_id = created["services"][0]["id"]
    res = client.patch(
        f"/admin/billers/{biller_id}/services/{service_id}",
        json={"min_amount": "10.00"},
        headers={"X-User-Role": "admin"},
    )
    assert res.status_code == 200
    assert res.json()["min_amount"] == "10.00"

    # Disable biller
    res = client.post(f"/admin/billers/{biller_id}/disable", headers={"X-User-Role": "admin"})
    assert res.status_code == 200
    assert res.json()["active"] is False

    # Disabled biller no longer visible in customer list
    res = client.get("/billers")
    names = [b["name"] for b in res.json()]
    assert "NetCo" not in names

    # But admin can still see it (history preserved / admin view)
    res = client.get("/admin/billers", headers={"X-User-Role": "admin"})
    all_names = [b["name"] for b in res.json()]
    assert "NetCo" in all_names

    # And it cannot be fetched via the customer detail endpoint
    res = client.get(f"/billers/{biller_id}")
    assert res.status_code == 404


def test_non_admin_cannot_manage_billers(client):
    payload = {
        "name": "BadCo",
        "protocol": "REST_JSON",
        "active": True,
        "services": [
            {
                "service_type": "ELECTRICITY",
                "required_fields": [{"name": "meter_number", "label": "Meter number"}],
                "min_amount": "5.00",
                "max_amount": "10000.00",
            }
        ],
    }
    # default role is "customer" (and also explicit customer)
    res = client.post("/admin/billers", json=payload)
    assert res.status_code == 403

    res = client.post("/admin/billers", json=payload, headers={"X-User-Role": "customer"})
    assert res.status_code == 403

    res = client.post("/admin/billers/1/disable", headers={"X-User-Role": "customer"})
    assert res.status_code == 403

    # Ensure no side effect
    res = client.get("/billers")
    names = [b["name"] for b in res.json()]
    assert "BadCo" not in names


def test_admin_update_biller_name_and_protocol(client):
    res = client.patch(
        "/admin/billers/1",
        json={"name": "ElectroCo EG", "protocol": "REST_JSON"},
        headers={"X-User-Role": "admin"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["name"] == "ElectroCo EG"
    assert body["protocol"] == "REST_JSON"


def test_reject_invalid_service_amounts(client):
    # max < min
    payload = {
        "name": "BrokenCo",
        "protocol": "REST_JSON",
        "active": True,
        "services": [
            {
                "service_type": "WATER",
                "required_fields": [{"name": "account_number", "label": "Account number"}],
                "min_amount": "100.00",
                "max_amount": "50.00",
            }
        ],
    }
    res = client.post("/admin/billers", json=payload, headers={"X-User-Role": "admin"})
    assert res.status_code == 422
