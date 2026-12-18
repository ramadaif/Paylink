from __future__ import annotations

import threading
from dataclasses import dataclass, fields, replace
from decimal import Decimal, InvalidOperation
from typing import ClassVar

from app.audit.log import AuditLog


@dataclass(frozen=True)
class FraudConfig:
    min_payment: Decimal = Decimal(5)
    max_payment: Decimal = Decimal(10000)
    daily_limit_basic: Decimal = Decimal(5000)
    daily_limit_verified: Decimal = Decimal(30000)
    velocity_max_payments: int = 5
    velocity_window_seconds: int = 60
    velocity_block_minutes: int = 10

    def as_dict(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self)}


class InvalidConfigValue(ValueError):
    pass


class FraudConfigStore:
    """FR-24: limits can be changed by an admin without redeploying.

    The frozen dataclass is replaced, never mutated, so a payment already in
    progress keeps the values it started with.
    """

    _DECIMAL_FIELDS: ClassVar[frozenset[str]] = frozenset({
        "min_payment", "max_payment", "daily_limit_basic", "daily_limit_verified"
    })
    _INT_FIELDS: ClassVar[frozenset[str]] = frozenset({
        "velocity_max_payments", "velocity_window_seconds", "velocity_block_minutes"
    })

    def __init__(self, audit: AuditLog | None = None):
        self._config = FraudConfig()
        self._audit = audit if audit is not None else AuditLog()
        self._lock = threading.RLock()

    def get(self) -> FraudConfig:
        with self._lock:
            return self._config

    def update(self, actor: str, **changes) -> FraudConfig:
        with self._lock:
            old = self._config
            parsed: dict = {}
            for name, raw in changes.items():
                if raw is None:
                    continue
                if name not in old.as_dict():
                    raise InvalidConfigValue(f"unknown config field: {name}")
                if name in self._DECIMAL_FIELDS:
                    try:
                        value = Decimal(str(raw)).quantize(Decimal("0.01"))
                    except (InvalidOperation, ValueError) as exc:
                        raise InvalidConfigValue(f"{name} must be a number") from exc
                    if value < 0:
                        raise InvalidConfigValue(f"{name} cannot be negative")
                else:
                    try:
                        value = int(raw)
                    except (TypeError, ValueError) as exc:
                        raise InvalidConfigValue(f"{name} must be an integer") from exc
                    if value <= 0:
                        raise InvalidConfigValue(f"{name} must be positive")
                parsed[name] = value

            if (
                parsed.get("min_payment", old.min_payment)
                > parsed.get("max_payment", old.max_payment)
            ):
                raise InvalidConfigValue("min_payment cannot exceed max_payment")
            if (
                parsed.get("daily_limit_basic", old.daily_limit_basic)
                > parsed.get("daily_limit_verified", old.daily_limit_verified)
            ):
                raise InvalidConfigValue("basic daily limit cannot exceed verified limit")

            self._config = replace(old, **parsed)
            self._audit.record(
                actor,
                "FRAUD_CONFIG_UPDATED",
                "admin changed fraud/limit configuration",
                old={k: str(v) for k, v in old.as_dict().items()},
                new={k: str(v) for k, v in self._config.as_dict().items()},
            )
            return self._config
