import pytest
from fastapi.testclient import TestClient

from app.billers.store import reset_catalog_store
from app.main import app


@pytest.fixture(autouse=True)
def fresh_catalog():
    reset_catalog_store()
    yield
    reset_catalog_store()


@pytest.fixture
def client():
    return TestClient(app)


def test_list_billers_shows_only_active_billers(client):
    # Disable one biller as admin
    response = client.post(
        "/admin/billers/2/disable",
        headers={"X-User-Role": "admin"},
    )
    assert response.status_code == 200

    response = client.get("/billers")
    assert response.status_code == 200

    billers = response.json()
    names = [biller["name"] for biller in billers]

    assert "AquaCo" not in names
    assert "ElectroCo" in names
    assert "TopUpNet" in names
    assert all(biller["active"] is True for biller in billers)


def test_get_biller_shows_required_fields_and_limits(client):
    # ElectroCo is biller 1
    response = client.get("/billers/1")
    assert response.status_code == 200

    biller = response.json()
    assert biller["name"] == "ElectroCo"
    assert biller["active"] is True
    assert len(biller["services"]) == 1

    service = biller["services"][0]
    assert service["service_type"] == "ELECTRICITY"
    assert service["min_amount"] == "5.00"
    assert service["max_amount"] == "10000.00"
    assert service["required_fields"][0]["name"] == "meter_number"

    # TopUpNet is biller 3
    response = client.get("/billers/3")
    assert response.status_code == 200

    service = response.json()["services"][0]
    assert service["service_type"] == "MOBILE_TOPUP"
    assert service["required_fields"][0]["name"] == "phone_number"


def test_admin_can_add_edit_and_disable_biller(client):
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

    # Add a biller
    response = client.post(
        "/admin/billers",
        json=payload,
        headers={"X-User-Role": "admin"},
    )
    assert response.status_code == 201

    created = response.json()
    assert created["name"] == "NetCo"
    assert created["active"] is True

    biller_id = created["id"]
    service_id = created["services"][0]["id"]

    # Edit the service
    response = client.patch(
        f"/admin/billers/{biller_id}/services/{service_id}",
        json={"min_amount": "10.00"},
        headers={"X-User-Role": "admin"},
    )
    assert response.status_code == 200
    assert response.json()["min_amount"] == "10.00"

    # Disable the biller
    response = client.post(
        f"/admin/billers/{biller_id}/disable",
        headers={"X-User-Role": "admin"},
    )
    assert response.status_code == 200
    assert response.json()["active"] is False

    # Disabled billers should not appear in the customer list
    response = client.get("/billers")
    names = [biller["name"] for biller in response.json()]
    assert "NetCo" not in names

    # Admin can still see disabled billers
    response = client.get(
        "/admin/billers",
        headers={"X-User-Role": "admin"},
    )
    all_names = [biller["name"] for biller in response.json()]
    assert "NetCo" in all_names

    # Customers cannot fetch disabled billers
    response = client.get(f"/billers/{biller_id}")
    assert response.status_code == 404


def test_non_admin_cannot_manage_billers(client):
    payload = {
        "name": "BadCo",
        "protocol": "REST_JSON",
        "active": True,
        "services": [
            {
                "service_type": "ELECTRICITY",
                "required_fields": [
                    {"name": "meter_number", "label": "Meter number"}
                ],
                "min_amount": "5.00",
                "max_amount": "10000.00",
            }
        ],
    }

    # Default role is customer
    response = client.post("/admin/billers", json=payload)
    assert response.status_code == 403

    response = client.post(
        "/admin/billers",
        json=payload,
        headers={"X-User-Role": "customer"},
    )
    assert response.status_code == 403

    response = client.post(
        "/admin/billers/1/disable",
        headers={"X-User-Role": "customer"},
    )
    assert response.status_code == 403

    # Check that no biller was added
    response = client.get("/billers")
    names = [biller["name"] for biller in response.json()]
    assert "BadCo" not in names


def test_admin_update_biller_name_and_protocol(client):
    response = client.patch(
        "/admin/billers/1",
        json={"name": "ElectroCo EG", "protocol": "REST_JSON"},
        headers={"X-User-Role": "admin"},
    )
    assert response.status_code == 200

    biller = response.json()
    assert biller["name"] == "ElectroCo EG"
    assert biller["protocol"] == "REST_JSON"


def test_reject_invalid_service_amounts(client):
    payload = {
        "name": "BrokenCo",
        "protocol": "REST_JSON",
        "active": True,
        "services": [
            {
                "service_type": "WATER",
                "required_fields": [
                    {"name": "account_number", "label": "Account number"}
                ],
                "min_amount": "100.00",
                "max_amount": "50.00",
            }
        ],
    }

    response = client.post(
        "/admin/billers",
        json=payload,
        headers={"X-User-Role": "admin"},
    )
    assert response.status_code == 422
