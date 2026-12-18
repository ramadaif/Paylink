from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.fees import config
from app.fees.limits import LimitExceeded, check_payment_limits
from app.fees.service import calculate_fee
from app.main import app

ADMIN = {"X-User-Role": "admin"}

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
def restore_config():
    saved = {name: getattr(config, name) for name in CONFIG_NAMES}
    saved_promotion = dict(config.PROMOTION)
    yield
    for name, value in saved.items():
        setattr(config, name, value)
    config.PROMOTION.clear()
    config.PROMOTION.update(saved_promotion)


@pytest.fixture
def client():
    return TestClient(app)


def test_get_fee_config_shows_the_brief_numbers(client):
    response = client.get("/admin/fees-config", headers=ADMIN)

    assert response.status_code == 200
    data = response.json()
    assert data["fixed_fee"] == "2.50"
    assert data["topup_rate"] == "0.015"
    assert data["topup_min"] == "1.00"
    assert data["internet_threshold"] == "200"
    assert data["internet_low"] == "2.00"
    assert data["internet_high"] == "4.00"
    assert data["commission_rate"] == "0.40"
    assert data["daily_limit_basic"] == "5000.00"
    assert data["daily_limit_verified"] == "30000.00"
    assert data["min_single_payment"] == "5.00"
    assert data["max_single_payment"] == "10000.00"
    assert data["velocity_max_payments"] == 5
    assert data["velocity_window_seconds"] == 60
    assert data["velocity_block_minutes"] == 10
    assert data["biller_timeout_seconds"] == 10
    assert data["requery_schedule_seconds"] == [60, 300, 900]
    assert data["notification_max_retries"] == 3
    assert data["promotion"] == {"biller": None, "start": None, "end": None}


def test_non_admin_cannot_change_fees_or_limits(client):
    assert client.get("/admin/fees-config").status_code == 403
    assert client.get(
        "/admin/fees-config", headers={"X-User-Role": "customer"}
    ).status_code == 403
    assert client.patch("/admin/fees-config", json={"fixed_fee": "9.00"}).status_code == 403
    response = client.patch(
        "/admin/fees-config",
        headers={"X-User-Role": "customer"},
        json={"min_single_payment": "50.00"},
    )
    assert response.status_code == 403
    assert config.FIXED_FEE == Decimal("2.50")
    assert config.MIN_SINGLE_PAYMENT == Decimal("5.00")


def test_admin_changes_fee_and_next_calculation_uses_it(client):
    response = client.patch(
        "/admin/fees-config",
        headers=ADMIN,
        json={"fixed_fee": "3.25", "topup_min": "1.50"},
    )

    assert response.status_code == 200
    assert response.json()["fixed_fee"] == "3.25"
    assert calculate_fee("electricity", "350.00") == Decimal("3.25")
    assert calculate_fee("water", "100.00") == Decimal("3.25")
    assert calculate_fee("mobile", "10.00") == Decimal("1.50")

    quote = client.get("/fees/quote", params={"service": "electricity", "amount": "350.00"})
    assert quote.status_code == 200
    assert quote.json()["fee"] == "3.25"
    assert quote.json()["commission"] == "1.30"


def test_admin_changes_limits_and_next_check_uses_them(client):
    response = client.patch(
        "/admin/fees-config",
        headers=ADMIN,
        json={
            "min_single_payment": "10.00",
            "max_single_payment": "500.00",
            "daily_limit_basic": "100.00",
        },
    )

    assert response.status_code == 200
    with pytest.raises(LimitExceeded, match="minimum"):
        check_payment_limits(amount=Decimal("7.00"))
    with pytest.raises(LimitExceeded, match="maximum"):
        check_payment_limits(amount=Decimal("600.00"))
    with pytest.raises(LimitExceeded, match="daily"):
        check_payment_limits(amount=Decimal("20.00"), spent_today=Decimal("90.00"))
    # Verified accounts keep their own daily limit.
    check_payment_limits(amount=Decimal("20.00"), verification_level="verified")


def test_admin_sets_and_clears_a_promotion(client):
    response = client.patch(
        "/admin/fees-config",
        headers=ADMIN,
        json={
            "promotion_biller": "water",
            "promotion_start": "2026-12-01",
            "promotion_end": "2026-12-31",
        },
    )

    assert response.status_code == 200
    assert response.json()["promotion"] == {
        "biller": "water",
        "start": "2026-12-01",
        "end": "2026-12-31",
    }
    assert calculate_fee("water", "100.00", today=date(2026, 12, 10)) == Decimal("0.00")
    assert calculate_fee("water", "100.00", today=date(2027, 1, 5)) == Decimal("2.50")

    cleared = client.patch(
        "/admin/fees-config", headers=ADMIN, json={"promotion_biller": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["promotion"] == {"biller": None, "start": None, "end": None}


def test_admin_rejects_invalid_fee_or_limit_values(client):
    bad_requests = [
        {"fixed_fee": "-1.00"},
        {"topup_rate": "1.5"},
        {"min_single_payment": "9000.00", "max_single_payment": "100.00"},
        {"daily_limit_basic": "40000.00", "daily_limit_verified": "30000.00"},
        {"internet_low": "5.00", "internet_high": "2.00"},
        {"requery_schedule_seconds": [60, 300]},
    ]
    for body in bad_requests:
        response = client.patch("/admin/fees-config", headers=ADMIN, json=body)
        assert response.status_code == 400, body

    # Nothing was changed by the rejected requests.
    assert config.FIXED_FEE == Decimal("2.50")
    assert config.MIN_SINGLE_PAYMENT == Decimal("5.00")
    assert config.MAX_SINGLE_PAYMENT == Decimal("10000.00")
    assert config.REQUERY_SCHEDULE_SECONDS == (60, 300, 900)


def test_quote_unknown_service_is_rejected(client):
    response = client.get("/fees/quote", params={"service": "gas", "amount": "100.00"})
    assert response.status_code == 400
