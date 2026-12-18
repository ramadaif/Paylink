from datetime import date
from decimal import Decimal

from app.fees import config
from app.fees.strategies import (
    FeeStrategy,
    FixedFee,
    PercentageFee,
    TieredFee,
)

STRATEGIES: dict[str, FeeStrategy] = {
    "electricity": FixedFee(),
    "water": FixedFee(),
    "mobile": PercentageFee(),
    "mobile_topup": PercentageFee(),
    "internet": TieredFee(),
}


def promotion_active(biller, today):
    promotion = config.PROMOTION

    if promotion["biller"] != biller:
        return False

    if promotion["start"] is None or promotion["end"] is None:
        return False

    return promotion["start"] <= today <= promotion["end"]


def calculate_fee(biller, amount, today=None):
    if today is None:
        today = date.today()

    biller = (biller or "").strip().lower()

    if promotion_active(biller, today):
        return Decimal("0.00")

    category = config.BILLER_CATEGORIES.get(biller, biller)

    if category not in STRATEGIES:
        raise ValueError(f"No fee rule for service '{biller}'")

    amount = Decimal(str(amount))

    return STRATEGIES[category].calculate(amount)


def calculate_commission(fee):
    commission = Decimal(str(fee)) * config.COMMISSION_RATE

    return commission.quantize(Decimal("0.01"))