from __future__ import annotations

import hashlib
import hmac
import json
import os

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel

app = FastAPI(title="ElectroCo Mock (v2)")

_BILLS = {
    "123456": 35000,  # piasters
    "100200": 15000,
}
_PAYMENTS: dict[str, dict] = {}


def _secret() -> str:
    return os.getenv("ELECTROCO_V2_SECRET", "dev-secret")


def _expected_signature(method: str, path: str, body: str) -> str:
    message = f"{method.upper()}|{path}|{body}"
    return hmac.new(_secret().encode(), message.encode(), hashlib.sha256).hexdigest()


class PayRequest(BaseModel):
    payment_ref: str
    meter_code: str
    amount_piasters: int


@app.get("/health")
def health():
    return {"status": "ok", "biller": "electroco", "version": "v2"}


@app.get("/api/v2/invoices/{meter_code}")
def get_invoice(meter_code: str, x_electroco_signature: str = Header(default="")):
    path = f"/api/v2/invoices/{meter_code}"
    if x_electroco_signature != _expected_signature("GET", path, ""):
        raise HTTPException(status_code=401, detail="invalid signature")

    amount = _BILLS.get(meter_code)
    if amount is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "Invoice not found"})
    return {"meter_code": meter_code, "amount_piasters": amount, "currency": "EGP"}


@app.post("/api/v2/payments")
async def pay(request: Request, x_electroco_signature: str = Header(default="")):
    body = (await request.body()).decode()
    path = "/api/v2/payments"
    if x_electroco_signature != _expected_signature("POST", path, body):
        raise HTTPException(status_code=401, detail="invalid signature")

    data = json.loads(body)
    req = PayRequest(**data)

    if req.payment_ref in _PAYMENTS:
        return _PAYMENTS[req.payment_ref]

    amount_due = _BILLS.get(req.meter_code)
    if amount_due is None:
        result = {"state": "refused", "provider_ref": f"EC2-{req.payment_ref}", "reason": "UNKNOWN_METER"}
        _PAYMENTS[req.payment_ref] = result
        return result

    if req.amount_piasters != amount_due:
        result = {"state": "refused", "provider_ref": f"EC2-{req.payment_ref}", "reason": "AMOUNT_MISMATCH"}
        _PAYMENTS[req.payment_ref] = result
        return result

    result = {
        "state": "paid",
        "provider_ref": f"EC2-{req.payment_ref}",
        "meter_code": req.meter_code,
        "amount_piasters": req.amount_piasters,
    }
    _PAYMENTS[req.payment_ref] = result
    return result


@app.get("/api/v2/payments/{payment_ref}")
def get_payment(payment_ref: str, x_electroco_signature: str = Header(default="")):
    path = f"/api/v2/payments/{payment_ref}"
    if x_electroco_signature != _expected_signature("GET", path, ""):
        raise HTTPException(status_code=401, detail="invalid signature")

    result = _PAYMENTS.get(payment_ref)
    if result is None:
        return {"state": "not_found", "payment_ref": payment_ref}
    return result
