from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class FraudConfig:
    min_payment: Decimal = Decimal("5")
    max_payment: Decimal = Decimal("10000")
    daily_limit_basic: Decimal = Decimal("5000")
    daily_limit_verified: Decimal = Decimal("30000")
    velocity_max_payments: int = 5
    velocity_window_seconds: int = 60
    velocity_block_minutes: int = 10