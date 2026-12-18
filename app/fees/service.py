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
