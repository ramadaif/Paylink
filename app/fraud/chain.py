from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal

from app.fraud.config import FraudConfig


class FraudRejected(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class PaymentContext:
    amount: Decimal
    account_status: str          # active / blocked
    verification_level: str      # basic / verified
    spent_today: Decimal         # مجموع مدفوعات النهارده قبل الطلب ده
    payments_last_minute: int    # عدد المدفوعات السابقة في آخر 60 ثانية


class FraudCheck(ABC):
    def __init__(self):
        self._next: FraudCheck | None = None

    def set_next(self, nxt: FraudCheck) -> FraudCheck:
        self._next = nxt
        return nxt

    def handle(self, context: PaymentContext) -> None:
        self.check(context)  # بيرمي FraudRejected لو في مشكلة
        if self._next:
            self._next.handle(context)

    @abstractmethod
    def check(self, context: PaymentContext) -> None: ...


class BlockedAccountCheck(FraudCheck):
    def check(self, context):
        if context.account_status == "blocked":
            raise FraudRejected("ACCOUNT_BLOCKED")


class SingleLimitCheck(FraudCheck):
    def __init__(self, config: FraudConfig):
        super().__init__()
        self.config = config

    def check(self, context):
        if context.amount < self.config.min_payment:
            raise FraudRejected("BELOW_MINIMUM")
        if context.amount > self.config.max_payment:
            raise FraudRejected("ABOVE_MAXIMUM")


class DailyLimitCheck(FraudCheck):
    def __init__(self, config: FraudConfig):
        super().__init__()
        self.config = config

    def check(self, context):
        limit = (
            self.config.daily_limit_verified
            if context.verification_level == "verified"
            else self.config.daily_limit_basic
        )
        if context.spent_today + context.amount > limit:
            raise FraudRejected("DAILY_LIMIT_EXCEEDED")


class VelocityCheck(FraudCheck):
    def __init__(self, config: FraudConfig):
        super().__init__()
        self.config = config

    def check(self, context):
        if context.payments_last_minute >= self.config.velocity_max_payments:
            raise FraudRejected("VELOCITY_EXCEEDED")


def build_default_chain(config: FraudConfig | None = None) -> FraudCheck:
    config = config or FraudConfig()
    first = BlockedAccountCheck()
    first.set_next(SingleLimitCheck(config)) \
         .set_next(DailyLimitCheck(config)) \
         .set_next(VelocityCheck(config))
    return first