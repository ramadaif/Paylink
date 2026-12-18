from __future__ import annotations

from decimal import Decimal, InvalidOperation

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="TopUpNet Mock (async)")

_TOPUPS: dict[str, Decimal] = {
    "01000000001": Decimal("50.00"),
    "01000000002": Decimal("100.00"),
}
_PAYMENTS: dict[str, dict] = {}


class PayRequest(BaseModel):
    reference: str
    phone_number: str
    amount: str


@app.get("/health")
def health():
    return {"status": "ok", "biller": "topupnet"}


@app.get("/topups/{phone_number}")
def get_topup(phone_number: str):
    amount = _TOPUPS.get(phone_number)
    if amount is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Phone not found"})
    return {"phone_number": phone_number, "amount_due": str(amount), "currency": "EGP"}


@app.post("/payments")
def pay(req: PayRequest):
    # Idempotent: same reference => same accepted response.
    if req.reference in _PAYMENTS:
        return _PAYMENTS[req.reference]

    if req.phone_number not in _TOPUPS:
        result = {"status": "refused", "reason": "UNKNOWN_PHONE", "reference": req.reference}
        _PAYMENTS[req.reference] = result
        return result

    try:
        Decimal(req.amount)
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=400, detail="Invalid amount")

    # Async biller: accept now, callback comes later with success/failed.
    result = {
        "status": "accepted",
        "provider_reference": f"TU-{req.reference}",
        "reference": req.reference,
    }
    _PAYMENTS[req.reference] = result
    return result


@app.get("/payments/{reference}")
def get_payment(reference: str):
    result = _PAYMENTS.get(reference)
    if result is None:
        return {"status": "not_found", "reference": reference}
    return result
