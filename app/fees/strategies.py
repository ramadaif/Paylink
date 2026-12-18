from abc import ABC, abstractmethod
from decimal import ROUND_HALF_UP, Decimal

from app.fees import config


class FeeStrategy(ABC):
    @abstractmethod
    def calculate(self, amount: Decimal) -> Decimal:
        """Return the service fee for this amount."""


class FixedFee(FeeStrategy):
    def calculate(self, amount: Decimal) -> Decimal:
        return config.FIXED_FEE


class PercentageFee(FeeStrategy):
    def calculate(self, amount: Decimal) -> Decimal:
        fee = (amount * config.TOPUP_RATE).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return max(fee, config.TOPUP_MIN)


class TieredFee(FeeStrategy):
    def calculate(self, amount: Decimal) -> Decimal:
        if amount <= config.INTERNET_THRESHOLD:
            return config.INTERNET_LOW
        return config.INTERNET_HIGH