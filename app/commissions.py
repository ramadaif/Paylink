from decimal import ROUND_HALF_UP, Decimal

COMMISSION_RATE = Decimal("0.40")


def calculate_commission(fee: Decimal) -> Decimal:
    """Return the agent commission earned on a service fee."""
    return (Decimal(str(fee)) * COMMISSION_RATE).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
