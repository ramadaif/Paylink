from decimal import Decimal

import pytest

from app.fraud.chain import FraudRejected, PaymentContext, build_default_chain


def ctx(**overrides):
    base = {
        "amount": Decimal("352.50"),
        "account_status": "active",
        "verification_level": "basic",
        "spent_today": Decimal("0.00"),
        "payments_last_minute": 0,
    }
    base.update(overrides)
    return PaymentContext(**base)


def reason_of(context):
    with pytest.raises(FraudRejected) as e:
        build_default_chain().handle(context)
    return e.value.reason


def test_valid_payment_passes():
    build_default_chain().handle(ctx())  # مفيش exception


def test_blocked_account_rejected():
    assert reason_of(ctx(account_status="blocked")) == "ACCOUNT_BLOCKED"


def test_amount_below_minimum_rejected():
    assert reason_of(ctx(amount=Decimal("4.99"))) == "BELOW_MINIMUM"


def test_amount_above_maximum_rejected():
    assert reason_of(ctx(amount=Decimal("10000.01"))) == "ABOVE_MAXIMUM"


def test_basic_daily_limit_exceeded():
    c = ctx(spent_today=Decimal("4800.00"), amount=Decimal("300.00"))
    assert reason_of(c) == "DAILY_LIMIT_EXCEEDED"


def test_basic_daily_limit_exactly_reached_is_allowed():
    build_default_chain().handle(
        ctx(spent_today=Decimal("4700.00"), amount=Decimal("300.00"))
    )


def test_verified_has_higher_daily_limit():
    build_default_chain().handle(
        ctx(verification_level="verified",
            spent_today=Decimal("4800.00"), amount=Decimal("300.00"))
    )


def test_velocity_rule_rejects_sixth_payment_in_a_minute():
    assert reason_of(ctx(payments_last_minute=5)) == "VELOCITY_EXCEEDED"


def test_blocked_is_checked_before_other_rules():
    c = ctx(account_status="blocked", amount=Decimal("1.00"))
    assert reason_of(c) == "ACCOUNT_BLOCKED"