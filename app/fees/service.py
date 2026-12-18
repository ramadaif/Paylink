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


def promotion_active(biller, today):
    promotion = config.PROMOTION

    if promotion["biller"] != biller:
        return False

    if promotion["start"] is None or promotion["end"] is None:
        return False

    if promotion["start"] <= today <= promotion["end"]:
        return True

    return False


def calculate_fee(biller, amount, today=None):
    if today is None:
        today = date.today()

    biller = biller.lower()

    if promotion_active(biller, today):
        return Decimal("0.00")

    category = config.BILLER_CATEGORIES.get(biller, biller)
    amount = Decimal(str(amount))

    strategy = STRATEGIES[category]

    return strategy.calculate(amount)


def calculate_commission(fee):
    commission = fee * config.COMMISSION_RATE

    return commission.quantize(Decimal("0.01"))
