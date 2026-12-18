from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.billers.adapters_member2 import get_biller_adapter
from app.billers.billers import get_biller_store
from app.fees import config as fees_config
from app.fees.service import calculate_fee

# ---------- models (simple) ---------- #


class Payment(BaseModel):
    reference: str
    biller_name: str
    account_ref: str
    bill_amount: Decimal
    fee_amount: Decimal
    total_amount: Decimal
    status: str = "INITIATED"  # INITIATED, FUNDS_HELD, SENT_TO_BILLER, COMPLETED, FAILED, UNKNOWN, REFUNDED
    held: bool = False
    failure_reason: str | None = None
    provider_reference: str | None = None
    history: list[str] = []
    retry_schedule_seconds: list[int] = []
    created_at: str = ""


@dataclass
class CallbackLog:
    reference: str
    outcome: str
    status: str  # APPLIED, DUPLICATE_IGNORED, UNKNOWN_REFERENCE
    note: str = ""


class PaymentStore:
    def __init__(self):
        self.payments: dict[str, Payment] = {}
        self.callback_logs: list[CallbackLog] = []

    def get(self, reference: str) -> Payment | None:
        return self.payments.get(reference)

    def create(self, reference: str, biller_name: str, account_ref: str, bill_amount: Decimal, fee_amount: Decimal) -> Payment:
        if reference in self.payments:
            return self.payments[reference]
        p = Payment(
            reference=reference,
            biller_name=biller_name,
            account_ref=account_ref,
            bill_amount=bill_amount,
            fee_amount=fee_amount,
            total_amount=bill_amount + fee_amount,
            status="INITIATED",
            held=False,
            history=["INITIATED: payment created"],
            created_at=datetime.now(UTC).date().isoformat(),
        )
        self.payments[reference] = p
        return p

    def set_status(self, p: Payment, status: str, note: str):
        p.history.append(f"{status}: {note}")
        p.status = status

    def list(self) -> list[Payment]:
        return list(self.payments.values())


store = PaymentStore()


def get_payment_store() -> PaymentStore:
    return store


def reset_payment_store() -> PaymentStore:
    global store
    store = PaymentStore()
    return store


# ---------- biller adapters (simple factory) ----------
# ElectroCo v2 change is isolated here (adapter selection + config).
# Payment logic stays the same; only the ElectroCo adapter/config changes for v2.

ELECTROCO_URL = "http://electroco-mock:9001"
TOPUPNET_URL = "http://topupnet-mock:9002"
TIMEOUT_SECONDS = 10.0
ELECTROCO_SECRET = "dev-secret"


def _adapter(
    biller_name: str,
    *,
    electroco_url: str,
    topupnet_url: str,
    timeout: float,
    electroco_secret: str = ELECTROCO_SECRET,
):
    return get_biller_adapter(
        biller_name,
        electroco_url=electroco_url,
        topupnet_url=topupnet_url,
        timeout=timeout,
        electroco_secret=electroco_secret,
    )


def pay_bill(
    store: PaymentStore,
    *,
    reference: str,
    biller_name: str,
    account_ref: str,
    bill_amount: Decimal,
    fee_amount: Decimal,
    electroco_url: str = ELECTROCO_URL,
    topupnet_url: str = TOPUPNET_URL,
    timeout: float = TIMEOUT_SECONDS,
    electroco_secret: str = ELECTROCO_SECRET,
) -> Payment:
    # fee_amount is calculated server-side by the API layer; kept as parameter for tests/internal use.
    p = store.create(reference, biller_name, account_ref, bill_amount, fee_amount)
    if p.status != "INITIATED":
        return p

    # hold funds (simple simulation)
    store.set_status(p, "FUNDS_HELD", "funds held")
    p.held = True
    store.set_status(p, "SENT_TO_BILLER", "request sent to biller")

    try:
        adapter = _adapter(
            biller_name,
            electroco_url=electroco_url,
            topupnet_url=topupnet_url,
            timeout=timeout,
            electroco_secret=electroco_secret,
        )
        # send the bill amount to the biller; fee is PayLink revenue (kept in total_amount)
        result = adapter.pay(reference, account_ref, bill_amount)
    except ValueError:
        result = {"status": "REFUSED", "reason": "unknown biller"}

    if result["status"] == "CONFIRMED":
        store.set_status(p, "COMPLETED", "biller confirmed")
        p.held = False
        p.provider_reference = result.get("provider_reference")
    elif result["status"] == "ACCEPTED":
        # async (TopUpNet): wait for callback, keep held
        p.provider_reference = result.get("provider_reference")
        p.history.append("WAITING_CALLBACK: biller accepted, waiting for callback")
    elif result["status"] == "TIMEOUT":
        # HARD CASE 2: timeout -> Unknown, money stays held, no auto refund
        store.set_status(p, "UNKNOWN", "no answer within timeout")
        p.held = True
        with fees_config.LOCK:
            schedule = list(fees_config.REQUERY_SCHEDULE_SECONDS)
            timeout_seconds = fees_config.BILLER_TIMEOUT_SECONDS
        p.retry_schedule_seconds = schedule
        p.history.append(f"REQUERY_SCHEDULED: {schedule} (max {len(schedule)}, timeout {timeout_seconds}s)")
    else:
        # refused/error -> fail then refund hold
        store.set_status(p, "FAILED", result.get("reason", "refused"))
        p.failure_reason = result.get("reason")
        store.set_status(p, "REFUNDED", "hold released")
        p.held = False

    return p


def requery_unknown(
    store: PaymentStore,
    reference: str,
    attempt_no: int,
    electroco_url: str = ELECTROCO_URL,
    timeout: float = TIMEOUT_SECONDS,
    electroco_secret: str = ELECTROCO_SECRET,
) -> Payment:
    p = store.get(reference)
    if p is None:
        raise ValueError("payment not found")
    if p.status != "UNKNOWN":
        return p
    with fees_config.LOCK:
        max_attempts = len(fees_config.REQUERY_SCHEDULE_SECONDS)
    if attempt_no < 1 or attempt_no > max_attempts:
        raise ValueError(f"attempt must be 1-{max_attempts}")

    # only ElectroCo in this simple demo
    adapter = _adapter(
        "electroco",
        electroco_url=electroco_url,
        topupnet_url=TOPUPNET_URL,
        timeout=timeout,
        electroco_secret=electroco_secret,
    )
    result = adapter.query(reference)
    p.history.append(f"REQUERY_{attempt_no}: {result['status']}")

    if result["status"] == "CONFIRMED":
        store.set_status(p, "COMPLETED", f"re-query {attempt_no}: biller confirmed")
        p.held = False
    elif result["status"] == "REFUSED":
        store.set_status(p, "FAILED", f"re-query {attempt_no}: biller confirmed not received")
        store.set_status(p, "REFUNDED", "hold released after confirmed non-receipt")
        p.held = False
    else:
        # no answer -> stay UNKNOWN, keep hold, NEVER auto refund
        p.history.append("NO_ANSWER: still UNKNOWN, money still held")
    return p


def apply_callback(store: PaymentStore, reference: str, outcome: str) -> CallbackLog:
    outcome = outcome.strip().lower()
    p = store.get(reference)
    if p is None:
        log = CallbackLog(reference=reference, outcome=outcome, status="UNKNOWN_REFERENCE", note="no payment for reference")
        store.callback_logs.append(log)
        return log

    # hard case 6: duplicate callback ignored
    if p.status != "SENT_TO_BILLER":
        log = CallbackLog(reference=reference, outcome=outcome, status="DUPLICATE_IGNORED", note=f"payment already {p.status}")
        store.callback_logs.append(log)
        return log

    if outcome == "success":
        store.set_status(p, "COMPLETED", "callback success")
        p.held = False
        log = CallbackLog(reference=reference, outcome=outcome, status="APPLIED", note="completed")
        store.callback_logs.append(log)
        return log

    if outcome == "failed":
        store.set_status(p, "FAILED", "callback failed")
        store.set_status(p, "REFUNDED", "hold released after callback failure")
        p.held = False
        log = CallbackLog(reference=reference, outcome=outcome, status="APPLIED", note="failed_and_refunded")
        store.callback_logs.append(log)
        return log

    log = CallbackLog(reference=reference, outcome=outcome, status="INVALID_OUTCOME", note="unknown outcome")
    store.callback_logs.append(log)
    return log


# ---------- API ----------

router = APIRouter()


class PayIn(BaseModel):
    reference: str
    biller_name: str
    account_ref: str
    bill_amount: Decimal = Field(gt=0)


class RequeryIn(BaseModel):
    attempt_no: int = Field(ge=1, le=3)


class CallbackIn(BaseModel):
    reference: str
    status: str


def get_callback_secret() -> str:
    import os

    return os.getenv("TOPUPNET_CALLBACK_SECRET", "dev-callback-secret")


def get_electroco_url() -> str:
    import os

    return os.getenv("ELECTROCO_BASE_URL", ELECTROCO_URL)


def get_topupnet_url() -> str:
    import os

    return os.getenv("TOPUPNET_BASE_URL", TOPUPNET_URL)


def get_timeout() -> float:
    with fees_config.LOCK:
        return float(fees_config.BILLER_TIMEOUT_SECONDS)



def get_electroco_secret() -> str:
    import os

    return os.getenv("ELECTROCO_SECRET", ELECTROCO_SECRET)


def _validate_against_catalog(biller, account_ref: str, bill_amount: Decimal):
    # pick the first active service (simple; request doesn't specify service type)
    service = None
    for s in biller.services:
        if s.active:
            service = s
            break
    if service is None:
        raise HTTPException(status_code=400, detail="Biller has no active service")

    # required fields
    for f in service.required_fields:
        name = f.get("name")
        if name and not str(account_ref).strip():
            raise HTTPException(status_code=400, detail=f"Missing required field: {name}")
        pattern = f.get("pattern")
        if pattern:
            import re

            if not re.fullmatch(pattern, str(account_ref)):
                raise HTTPException(status_code=400, detail=f"Invalid {name}")

    # min/max amount rules
    if bill_amount < service.min_amount or bill_amount > service.max_amount:
        raise HTTPException(status_code=400, detail="Amount outside allowed range")
    return service


@router.post("/payments/pay-bill")
def pay_bill_api(
    payload: PayIn,
    pstore: Annotated[PaymentStore, Depends(get_payment_store)],
    bstore: Annotated[object, Depends(get_biller_store)],
):
    # make sure biller exists and is active
    found = None
    for b in bstore.list(active_only=True):
        if b.name.lower() == payload.biller_name.lower():
            found = b
            break
    if found is None:
        raise HTTPException(status_code=404, detail="Biller not found or disabled")

    service = _validate_against_catalog(found, payload.account_ref, payload.bill_amount)
    fee_amount = calculate_fee(service.service_type, payload.bill_amount)

    p = pay_bill(
        pstore,
        reference=payload.reference,
        biller_name=found.name,
        account_ref=payload.account_ref,
        bill_amount=payload.bill_amount,
        fee_amount=fee_amount,
        electroco_url=get_electroco_url(),
        topupnet_url=get_topupnet_url(),
        timeout=get_timeout(),
        electroco_secret=get_electroco_secret(),
    )
    return p.model_dump()


@router.get("/payments/{reference}")
def get_payment(reference: str, pstore: Annotated[PaymentStore, Depends(get_payment_store)]):
    p = pstore.get(reference)
    if p is None:
        raise HTTPException(status_code=404, detail="payment not found")
    return p.model_dump()


@router.post("/payments/{reference}/requery")
def requery_api(reference: str, payload: RequeryIn, pstore: Annotated[PaymentStore, Depends(get_payment_store)]):
    try:
        p = requery_unknown(
            pstore,
            reference,
            payload.attempt_no,
            electroco_url=get_electroco_url(),
            timeout=get_timeout(),
            electroco_secret=get_electroco_secret(),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return p.model_dump()


@router.post("/callbacks/topupnet")
def topupnet_callback(
    payload: CallbackIn,
    pstore: Annotated[PaymentStore, Depends(get_payment_store)],
    x_callback_secret: str = Header(default="", alias="X-Callback-Secret"),
):
    # simple shared-secret verification (placeholder; real signature/HMAC should replace this)
    if x_callback_secret != get_callback_secret():
        raise HTTPException(status_code=401, detail="invalid callback secret")
    log = apply_callback(pstore, payload.reference, payload.status)
    p = pstore.get(payload.reference)
    return {
        "reference": log.reference,
        "outcome": log.outcome,
        "callback_status": log.status,
        "payment_status": (p.status if p else None),
        "held": (p.held if p else None),
        "note": log.note,
    }
