from datetime import date
from decimal import Decimal

from app.fees import config
from app.fees.strategies import FeeStrategy, FixedFee, PercentageFee, TieredFee

STRATEGIES: dict[str, FeeStrategy] = {
    "electricity": FixedFee(),
    "water": FixedFee(),
    "mobile": PercentageFee(),
    "internet": TieredFee(),
}


def _promotion_active(biller: str, today: date) -> bool:
    promo = config.PROMOTION
    return (
        promo["biller"] == biller
        and promo["start"] is not None
        and promo["end"] is not None
        and promo["start"] <= today <= promo["end"]
    )


def calculate_fee(biller: str, amount, today: date | None = None) -> Decimal:
    today = today or date.today()
    biller = biller.lower()
    if _promotion_active(biller, today):
        return Decimal("0.00")
    category = config.BILLER_CATEGORIES.get(biller, biller)
    return STRATEGIES[category].calculate(Decimal(str(amount)))


def calculate_commission(fee: Decimal) -> Decimal:
    return (fee * config.COMMISSION_RATE).quantize(Decimal("0.01"))