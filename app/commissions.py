from decimal import ROUND_HALF_UP, Decimal

from app.fees import config as fees_config

# Backwards-compatible snapshot; calculate_commission always reads the live
# admin-editable fees_config.COMMISSION_RATE.
COMMISSION_RATE = fees_config.COMMISSION_RATE


def calculate_commission(fee: Decimal) -> Decimal:
    """Return the agent commission earned on a service fee."""
    with fees_config.LOCK:
        rate = fees_config.COMMISSION_RATE
    return (Decimal(str(fee)) * rate).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
