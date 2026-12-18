
from __future__ import annotations

import asyncio
import os
import random
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

from fastapi import FastAPI, Request, Response


app = FastAPI(title="AquaCo Mock (SOAP/XML)")


# AquaCo bill numbers and their amounts.
_BILLS: dict[str, Decimal] = {
    "W-1001": Decimal("150.00"),
    "W-1002": Decimal("80.00"),
}

_PAYMENTS: dict[str, str] = {}


def _delay_seconds() -> float:
    delay = os.getenv("AQUACO_DELAY_SECONDS")

    if delay is not None:
        try:
            return float(delay)
        except ValueError:
            return 0.0

    return random.uniform(2, 4)


def _xml(body: str, status_code: int = 200) -> Response:
    return Response(
        content=f"<Envelope><Body>{body}</Body></Envelope>",
        media_type="application/xml",
        status_code=status_code,
    )


def _error(code: str, text: str) -> Response:
    body = (
        f"<Error><ResultCode>{code}</ResultCode>"
        f"<ResultText>{text}</ResultText></Error>"
    )

    return _xml(body)


def _pay_response(code: str, text: str, txn_ref: str) -> str:
    return (
        "<PayWaterBillResponse>"
        f"<TxnRef>{txn_ref}</TxnRef>"
        f"<ResultCode>{code}</ResultCode>"
        f"<ResultText>{text}</ResultText>"
        "</PayWaterBillResponse>"
    )


@app.get("/health")
def health():
    return {
        "status": "ok",
        "biller": "aquaco",
        "protocol": "SOAP_XML",
    }


@app.post("/inquiry")
async def inquiry(request: Request):
    body = await request.body()
    root = ET.fromstring(body)

    bill_number = root.findtext(".//BillNumber")

    if bill_number not in _BILLS:
        return _error("21", "UNKNOWN_BILL")

    amount = _BILLS[bill_number]

    response = (
        "<InquireWaterBillResponse>"
        f"<BillNumber>{bill_number}</BillNumber>"
        f"<AmountDue>{amount}</AmountDue>"
        "<Currency>EGP</Currency>"
        "</InquireWaterBillResponse>"
    )

    return _xml(response)


@app.post("/payments")
async def pay(request: Request):
    body = await request.body()
    root = ET.fromstring(body)

    reference = root.findtext(".//Reference") or ""
    bill_number = root.findtext(".//BillNumber")

    # Return the previous result for duplicate requests.
    if reference in _PAYMENTS:
        return Response(
            content=_PAYMENTS[reference],
            media_type="application/xml",
        )

    delay = _delay_seconds()

    if delay > 0:
        await asyncio.sleep(delay)

    if bill_number not in _BILLS:
        response = _pay_response("21", "UNKNOWN_BILL", "")
        _PAYMENTS[reference] = response

        return Response(content=response, media_type="application/xml")

    try:
        paid = Decimal(root.findtext(".//PaidAmount") or "")
    except (InvalidOperation, ValueError):
        return _error("22", "INVALID_AMOUNT")

    if paid <= 0:
        return _error("22", "INVALID_AMOUNT")

    if paid > _BILLS[bill_number]:
        response = _pay_response("12", "AMOUNT_ABOVE_BILL", "")
        _PAYMENTS[reference] = response

        return Response(content=response, media_type="application/xml")

    response = _pay_response("0", "PAID", f"AQ-{reference}")
    _PAYMENTS[reference] = response

    return Response(content=response, media_type="application/xml")


@app.get("/payments/{reference}")
def query_payment(reference: str):
    response = _PAYMENTS.get(reference)

    if response is None:
        return _error("24", "NOT_FOUND")

    return Response(
        content=response,
        media_type="application/xml",
    )
