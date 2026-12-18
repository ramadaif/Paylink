from datetime import date
from decimal import Decimal

from app.fees import config
from app.fees.service import calculate_commission, calculate_fee


def test_electricity_fixed_fee():
    assert calculate_fee("electricity", "350.00") == Decimal("2.50")


def test_water_fixed_fee():
    assert calculate_fee("water", "100.00") == Decimal("2.50")


def test_mobile_percentage_fee():
    assert calculate_fee("mobile", "100.00") == Decimal("1.50")


def test_mobile_minimum_fee():
    assert calculate_fee("mobile", "10.00") == Decimal("1.00")


def test_internet_tiers():
    assert calculate_fee("internet", "200.00") == Decimal("2.00")
    assert calculate_fee("internet", "201.00") == Decimal("4.00")


def test_promotion_makes_fee_zero(monkeypatch):
    monkeypatch.setitem(config.PROMOTION, "biller", "water")
    monkeypatch.setitem(config.PROMOTION, "start", date(2026, 12, 1))
    monkeypatch.setitem(config.PROMOTION, "end", date(2026, 12, 31))
    assert calculate_fee("water", "100.00", today=date(2026, 12, 10)) == Decimal("0.00")
    assert calculate_fee("water", "100.00", today=date(2027, 1, 5)) == Decimal("2.50")


def test_agent_commission_is_40_percent_of_fee():
    assert calculate_commission(Decimal("2.50")) == Decimal("1.00")