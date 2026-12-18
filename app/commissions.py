from decimal import ROUND_HALF_UP, Decimal

# Section 2.6 of the brief: agent commission is 40% of the service fee.
# Business numbers live in config (app.fees.config once the Fees module is
# merged in; kept here so this branch is self-contained).
COMMISSION_RATE = Decimal("0.40")


def calculate_commission(fee: Decimal) -> Decimal:
    """Return the agent commission earned on a service fee."""
    return (Decimal(str(fee)) * COMMISSION_RATE).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
