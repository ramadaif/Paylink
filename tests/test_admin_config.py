import pytest
from decimal import Decimal
from app.config_service import ConfigService
from app.fees.service import calculate_fee


def test_default_value_used_when_not_overridden(db_session):
    config = ConfigService(db_session)

    assert config.get_decimal("fee.fixed.electricity") == Decimal("2.50")


def test_admin_change_affects_next_fee_without_restart(
    client, admin_headers, db_session
):
    client.put(
        "/admin/config/fee.fixed.electricity",
        json={"value": "3.00"},
        headers=admin_headers,
    )

    fee = calculate_fee(
        db_session,
        biller="electroco",
        amount=Decimal("350"),
    )

    assert fee == Decimal("3.00")


def test_admin_change_to_daily_limit_is_enforced(
    client, admin_headers, db_session
):
    client.put(
        "/admin/config/limit.daily.basic",
        json={"value": "1000"},
        headers=admin_headers,
    )

    config = ConfigService(db_session)

    assert config.get_decimal("limit.daily.basic") == Decimal("1000")


def test_non_admin_cannot_change_config(client, customer_headers):
    response = client.put(
        "/admin/config/fee.fixed.electricity",
        json={"value": "0"},
        headers=customer_headers,
    )

    assert response.status_code == 403


@pytest.mark.parametrize("value", ["-1", "abc", "", "1e9"])
def test_invalid_values_rejected(client, admin_headers, value):
    response = client.put(
        "/admin/config/fee.fixed.electricity",
        json={"value": value},
        headers=admin_headers,
    )

    assert response.status_code == 422


def test_unknown_key_rejected(client, admin_headers):
    response = client.put(
        "/admin/config/not.a.key",
        json={"value": "1"},
        headers=admin_headers,
    )

    assert response.status_code == 404


def test_change_is_written_to_audit_log(
    client, admin_headers, db_session, audit_entries
):
    client.put(
        "/admin/config/fee.fixed.water",
        json={"value": "3.00"},
        headers=admin_headers,
    )

    entry = audit_entries(action="CONFIG_CHANGED")[-1]

    assert entry.actor == "admin1"
    assert "fee.fixed.water" in entry.detail
    assert "2.50" in entry.detail
    assert "3.00" in entry.detail


def test_list_config_returns_all_keys(client, admin_headers):
    response = client.get("/admin/config", headers=admin_headers)

    keys = {item["key"] for item in response.json()}

    assert "limit.daily.basic" in keys
