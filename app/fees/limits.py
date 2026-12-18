from decimal import Decimal

from app.fees import config


class LimitExceeded(ValueError):
    """Raised when a payment breaks a section 2.6 limit."""


def daily_limit(verification_level: str = "basic") -> Decimal:
    if verification_level == "verified":
        return config.DAILY_LIMIT_VERIFIED
    return config.DAILY_LIMIT_BASIC


def check_payment_limits(
    *,
    amount: Decimal,
    verification_level: str = "basic",
    spent_today: Decimal = Decimal("0.00"),
) -> None:
    """Check single-payment min/max and the daily limit for the account level.

    Reads the current settings on every call, so admin changes apply to the
    next payment without a redeploy.
    """
    amount = Decimal(str(amount))
    spent_today = Decimal(str(spent_today))
    if amount < config.MIN_SINGLE_PAYMENT:
        raise LimitExceeded(f"amount below minimum {config.MIN_SINGLE_PAYMENT}")
    if amount > config.MAX_SINGLE_PAYMENT:
        raise LimitExceeded(f"amount above maximum {config.MAX_SINGLE_PAYMENT}")
    limit = daily_limit(verification_level)
    if spent_today + amount > limit:
        raise LimitExceeded(f"daily limit {limit} exceeded")
