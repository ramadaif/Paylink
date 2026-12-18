from datetime import date
from decimal import Decimal

from datetime import date
from decimal import Decimal

from app.fees import config
from app.fees.strategies import FeeStrategy, FixedFee, PercentageFee, TieredFee

# Fee rules (section 2.6 of the brief). All money is Decimal, never float.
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

# The payment and biller APIs may pass a biller name instead of a service type.
ALIASES = {
    "electroco": "electricity",
    "aquaco": "water",
    "topupnet": "mobile",
}


def _category(name: str) -> str:
    key = (name or "").strip().lower()
    return ALIASES.get(key, key)


def _promotion_active(biller: str, today: date) -> bool:
    promo = config.PROMOTION
    if promo["biller"] is None or promo["start"] is None or promo["end"] is None:
        return False
    if not (promo["start"] <= today <= promo["end"]):
        return False
    return _category(promo["biller"]) == _category(biller)


def calculate_fee(biller: str, amount, today: date | None = None) -> Decimal:
    today = today or date.today()
    if _promotion_active(biller, today):
        return Decimal("0.00")
    category = _category(biller)
    if category not in STRATEGIES:
        raise KeyError(f"unknown service '{biller}'")
    return STRATEGIES[category].calculate(Decimal(str(amount)))


def calculate_commission(fee: Decimal) -> Decimal:
    return (Decimal(str(fee)) * config.COMMISSION_RATE).quantize(Decimal("0.01"))
