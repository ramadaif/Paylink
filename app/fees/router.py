from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.audit.log import AuditLog
from app.fees import config
from app.fees.service import calculate_commission, calculate_fee

router = APIRouter()

_audit = AuditLog()


def get_audit() -> AuditLog:
    """Shared audit log used by the wallet container's /support/audit view."""
    return _audit


def reset_audit() -> AuditLog:
    global _audit
    _audit = AuditLog()
    return _audit


MONEY_FIELDS = (
    "fixed_fee",
    "topup_min",
    "internet_threshold",
    "internet_low",
    "internet_high",
    "daily_limit_basic",
    "daily_limit_verified",
    "min_single_payment",
    "max_single_payment",
)
RATE_FIELDS = ("topup_rate", "commission_rate")
INT_FIELDS = (
    "velocity_max_payments",
    "velocity_window_seconds",
    "velocity_block_minutes",
    "biller_timeout_seconds",
    "notification_max_retries",
)
PROMOTION_FIELDS = ("promotion_biller", "promotion_start", "promotion_end")


def require_admin(x_user_role: str = Header(default="customer", alias="X-User-Role")) -> str:
    """Only admins can change fees and limits, same header as the biller admin API."""
    role = x_user_role.strip().lower()
    if role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
    return role


class FeeConfigUpdate(BaseModel):
    fixed_fee: Decimal | None = None
    topup_rate: Decimal | None = None
    topup_min: Decimal | None = None
    internet_threshold: Decimal | None = None
    internet_low: Decimal | None = None
    internet_high: Decimal | None = None
    commission_rate: Decimal | None = None
    daily_limit_basic: Decimal | None = None
    daily_limit_verified: Decimal | None = None
    min_single_payment: Decimal | None = None
    max_single_payment: Decimal | None = None
    velocity_max_payments: int | None = Field(default=None, ge=1)
    velocity_window_seconds: int | None = Field(default=None, ge=1)
    velocity_block_minutes: int | None = Field(default=None, ge=1)
    biller_timeout_seconds: int | None = Field(default=None, ge=1)
    requery_schedule_seconds: list[int] | None = None
    notification_max_retries: int | None = Field(default=None, ge=0)
    promotion_biller: str | None = None
    promotion_start: date | None = None
    promotion_end: date | None = None


def _as_dict() -> dict:
    data = {name: str(getattr(config, name.upper())) for name in MONEY_FIELDS + RATE_FIELDS}
    for name in INT_FIELDS:
        data[name] = getattr(config, name.upper())
    data["requery_schedule_seconds"] = list(config.REQUERY_SCHEDULE_SECONDS)
    promo = config.PROMOTION
    data["promotion"] = {
        "biller": promo["biller"],
        "start": promo["start"].isoformat() if promo["start"] else None,
        "end": promo["end"].isoformat() if promo["end"] else None,
    }
    return data


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


@router.get("/admin/fees-config")
def get_fee_config(_: str = Depends(require_admin)) -> dict:
    """Current fee rules, limits and timing values (section 2.6)."""
    with config.LOCK:
        return _as_dict()


@router.patch("/admin/fees-config")
def update_fee_config(
    payload: FeeConfigUpdate,
    actor: str = Depends(require_admin),
) -> dict:
    """Change fees, limits or timing without redeploying.

    The whole update is validated before anything is applied, so a rejected
    request leaves the configuration untouched. Applied changes are audited
    with the old and new values (US-22 / US-23).
    """
    updates = payload.model_dump(exclude_unset=True)

    with config.LOCK:
        old_values = _as_dict()
        candidate: dict = {
            name: getattr(config, name.upper()) for name in MONEY_FIELDS + RATE_FIELDS + INT_FIELDS
        }
        promotion = dict(config.PROMOTION)

        for name in MONEY_FIELDS:
            if name in updates:
                value = updates[name]
                if value is None:
                    raise _bad_request(f"{name} cannot be null")
                value = Decimal(str(value))
                if value < 0:
                    raise _bad_request(f"{name} must not be negative")
                candidate[name] = value

        for name in RATE_FIELDS:
            if name in updates:
                value = updates[name]
                if value is None:
                    raise _bad_request(f"{name} cannot be null")
                value = Decimal(str(value))
                if value < 0 or value > 1:
                    raise _bad_request(f"{name} must be between 0 and 1")
                candidate[name] = value

        for name in INT_FIELDS:
            if name in updates:
                if updates[name] is None:
                    raise _bad_request(f"{name} cannot be null")
                candidate[name] = updates[name]

        if "requery_schedule_seconds" in updates:
            schedule = updates["requery_schedule_seconds"]
            # The brief allows exactly 3 re-queries (at 1, 5 and 15 minutes by
            # default); an admin can change the delays, not the number of tries.
            if (
                not schedule
                or len(schedule) != 3
                or any(step <= 0 for step in schedule)
                or schedule != sorted(schedule)
            ):
                raise _bad_request("requery_schedule_seconds must be 3 increasing positive delays")
            candidate["requery_schedule_seconds"] = tuple(schedule)

        if any(name in updates for name in PROMOTION_FIELDS):
            biller = updates.get("promotion_biller", promotion["biller"])
            start = updates.get("promotion_start", promotion["start"])
            end = updates.get("promotion_end", promotion["end"])
            if biller is None:
                start = None
                end = None
            elif start is None or end is None:
                raise _bad_request("promotion needs both start and end dates")
            elif start > end:
                raise _bad_request("promotion end must be on or after start")
            promotion = {"biller": biller, "start": start, "end": end}

        if candidate["min_single_payment"] > candidate["max_single_payment"]:
            raise _bad_request("min_single_payment must not exceed max_single_payment")
        if candidate["daily_limit_basic"] > candidate["daily_limit_verified"]:
            raise _bad_request("daily_limit_basic must not exceed daily_limit_verified")
        if candidate["internet_low"] > candidate["internet_high"]:
            raise _bad_request("internet_low must not exceed internet_high")

        for name, value in candidate.items():
            setattr(config, name.upper(), value)
        config.PROMOTION.clear()
        config.PROMOTION.update(promotion)
        new_values = _as_dict()

    _audit.record(
        actor,
        "FEES_CONFIG_UPDATED",
        "admin changed fee/limit configuration",
        old=old_values,
        new=new_values,
    )
    return new_values


@router.get("/fees/quote")
def quote_fee(service: str, amount: Decimal) -> dict:
    """Quote the current fee and agent commission for a service and amount."""
    try:
        fee = calculate_fee(service, amount)
    except KeyError as exc:
        raise _bad_request(f"unknown service '{service}'") from exc
    return {
        "service": service,
        "amount": str(amount),
        "fee": str(fee),
        "commission": str(calculate_commission(fee)),
    }
