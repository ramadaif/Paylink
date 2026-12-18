from __future__ import annotations

import hashlib
import hmac
import json
import os

from fastapi import FastAPI, Header, HTTPException, Request

app = FastAPI(title="ElectroCo Mock")

# v2 uses piasters
BILLS = {"123456": 35000, "100200": 15000}
PAYMENTS: dict[str, dict] = {}


def _secret() -> str:
    return os.getenv("ELECTROCO_SECRET", "dev-secret")


def _sign(method: str, path: str, body: str) -> str:
    msg = f"{method.upper()}|{path}|{body}".encode()
    return hmac.new(_secret().encode(), msg, hashlib.sha256).hexdigest()


@app.get("/health")
def health():
    return {"status": "ok", "version": "v2"}


@app.get("/api/v2/invoices/{meter_code}")
def get_invoice(meter_code: str, x_signature: str = Header(default="")):
    path = f"/api/v2/invoices/{meter_code}"
    if x_signature != _sign("GET", path, ""):
        raise HTTPException(status_code=401, detail="invalid signature")
    if meter_code not in BILLS:
        raise HTTPException(status_code=404, detail="not found")
    return {"meter_code": meter_code, "amount_piasters": BILLS[meter_code], "currency": "EGP"}


@app.post("/api/v2/payments")
async def pay(request: Request, x_signature: str = Header(default="")):
    body = (await request.body()).decode()
    path = "/api/v2/payments"
    if x_signature != _sign("POST", path, body):
        raise HTTPException(status_code=401, detail="invalid signature")

    payload = json.loads(body)
    ref = payload["payment_ref"]      # v2 field name
    meter = payload["meter_code"]     # v2 field name
    int(payload["amount_piasters"])  # piasters (validated/received)

    if ref in PAYMENTS:
        return PAYMENTS[ref]

    if meter not in BILLS:
        result = {"state": "refused", "provider_ref": f"EC2-{ref}", "reason": "UNKNOWN_METER"}
    else:
        # accept the payment (demo: accept any amount >= due)
        result = {"state": "paid", "provider_ref": f"EC2-{ref}"}

    PAYMENTS[ref] = result
    return result


@app.get("/api/v2/payments/{payment_ref}")
def get_payment(payment_ref: str, x_signature: str = Header(default="")):
    path = f"/api/v2/payments/{payment_ref}"
    if x_signature != _sign("GET", path, ""):
        raise HTTPException(status_code=401, detail="invalid signature")
    return PAYMENTS.get(payment_ref, {"state": "not_found", "payment_ref": payment_ref})
