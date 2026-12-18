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
    if _promotion_active(biller, today):
        return Decimal("0.00")
    return STRATEGIES[biller].calculate(Decimal(str(amount)))


def calculate_commission(fee: Decimal) -> Decimal:
    return (fee * config.COMMISSION_RATE).quantize(Decimal("0.01"))
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

# Simple fee rules by service type (server-side). Defaults to 0 if unknown.
FEE_RULES = {
    "electricity": {"type": "flat", "value": Decimal("2.50")},
    "water": {"type": "flat", "value": Decimal("2.00")},
    "mobile": {"type": "flat", "value": Decimal("1.00")},
    "mobile_topup": {"type": "flat", "value": Decimal("1.00")},
    "internet": {"type": "flat", "value": Decimal("2.00")},
}


def calculate_fee(service_type: str, bill_amount: Decimal) -> Decimal:
    """Calculate PayLink fee server-side. Never trust client-provided fee."""
    key = (service_type or "").strip().lower()
    rule = FEE_RULES.get(key)
    if rule is None:
        return Decimal("0.00")
    if rule["type"] == "percent":
        fee = (Decimal(str(bill_amount)) * rule["value"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return fee
    # flat
    return Decimal(str(rule["value"])).quantize(Decimal("0.01"))
