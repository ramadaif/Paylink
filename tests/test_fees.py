from datetime import date
from decimal import Decimal

from app.fees import config
from app.fees.service import calculate_commission, calculate_fee


def test_electricity_fixed_fee():
    fee = calculate_fee("electricity", "350.00")
    assert fee == Decimal("2.50")


def test_water_fixed_fee():
    fee = calculate_fee("water", "100.00")
    assert fee == Decimal("2.50")


def test_mobile_percentage_fee():
    fee = calculate_fee("mobile", "100.00")
    assert fee == Decimal("1.50")


def test_mobile_minimum_fee():
    fee = calculate_fee("mobile", "10.00")
    assert fee == Decimal("1.00")


def test_internet_tiers():
    first_fee = calculate_fee("internet", "200.00")
    second_fee = calculate_fee("internet", "201.00")
    assert first_fee == Decimal("2.00")
    assert second_fee == Decimal("4.00")


def test_promotion_makes_fee_zero(monkeypatch):
    monkeypatch.setitem(config.PROMOTION, "biller", "water")
    monkeypatch.setitem(config.PROMOTION, "start", date(2026, 12, 1))
    monkeypatch.setitem(config.PROMOTION, "end", date(2026, 12, 31))
    promotion_day = date(2026, 12, 10)
    after_promotion = date(2027, 1, 5)

    assert calculate_fee("water", "100.00", today=promotion_day) == Decimal("0.00")
    assert calculate_fee("water", "100.00", today=after_promotion) == Decimal("2.50")


def test_agent_commission_is_40_percent_of_fee():
    commission = calculate_commission(Decimal("2.50"))
    assert commission == Decimal("1.00")
