from __future__ import annotations

import asyncio
import os
from decimal import Decimal, InvalidOperation

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="ElectroCo Mock (v1)")

# Simple in-memory bill directory and idempotent payment store.
_BILLS: dict[str, Decimal] = {
    "123456": Decimal("350.00"),
    "100200": Decimal("150.00"),
    "999001": Decimal("75.50"),
}
_PAYMENTS: dict[str, dict] = {}


def _delay_seconds() -> float:
    # Used to simulate the hard-case timeout (set ELECTROCO_DELAY_SECONDS=12).
    raw = os.getenv("ELECTROCO_DELAY_SECONDS", "0")
    try:
        return float(raw)
    except ValueError:
        return 0.0


def _force_status() -> str:
    # Optional: "refused" or "error" to force behavior in manual demos.
    return os.getenv("ELECTROCO_FORCE_STATUS", "").strip().lower()


class PayRequest(BaseModel):
    reference: str
    meter_number: str
    amount: str


@app.get("/health")
def health():
    return {"status": "ok", "biller": "electroco", "version": "v1"}


@app.get("/bills/{meter_number}")
def get_bill(meter_number: str):
    amount = _BILLS.get(meter_number)
    if amount is None:
        raise HTTPException(status_code=404, detail={"code": "BILL_NOT_FOUND", "message": "Bill not found"})
    return {"meter_number": meter_number, "amount_due": str(amount), "currency": "EGP"}


@app.post("/payments")
async def pay(req: PayRequest):
    delay = _delay_seconds()
    if delay > 0:
        # Simulates slow biller (hard case 2: 12s). Non-blocking for the mock server.
        await asyncio.sleep(delay)

    # Idempotency: same reference returns the original result.
    if req.reference in _PAYMENTS:
        return _PAYMENTS[req.reference]

    forced = _force_status()
    if forced == "refused":
        result = {
            "status": "refused",
            "provider_reference": f"EC-{req.reference}",
            "reason": "FORCED_REFUSAL",
        }
        _PAYMENTS[req.reference] = result
        return result
    if forced == "error":
        raise HTTPException(status_code=500, detail="forced error")

    amount_due = _BILLS.get(req.meter_number)
    if amount_due is None:
        result = {
            "status": "refused",
            "provider_reference": f"EC-{req.reference}",
            "reason": "UNKNOWN_METER",
        }
        _PAYMENTS[req.reference] = result
        return result

    try:
        amount = Decimal(req.amount)
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=400, detail={"code": "BAD_AMOUNT", "message": "Invalid amount"})

    if amount != amount_due:
        result = {
            "status": "refused",
            "provider_reference": f"EC-{req.reference}",
            "reason": "AMOUNT_MISMATCH",
        }
        _PAYMENTS[req.reference] = result
        return result

    result = {
        "status": "paid",
        "provider_reference": f"EC-{req.reference}",
        "meter_number": req.meter_number,
        "amount": str(amount_due),
        "currency": "EGP",
    }
    _PAYMENTS[req.reference] = result
    return result


@app.get("/payments/{reference}")
def get_payment(reference: str):
    """Re-query endpoint used by PayLink when a payment is Unknown (US-13)."""
    result = _PAYMENTS.get(reference)
    if result is None:
        # Biller has no record of this reference.
        return {"status": "not_found", "reference": reference, "reason": "NOT_FOUND"}
    return result
