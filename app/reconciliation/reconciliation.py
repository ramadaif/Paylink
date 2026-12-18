from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.payments.payments import PaymentStore, get_payment_store

router = APIRouter()


class ReconcileIn(BaseModel):
    biller_name: str
    business_date: str
    records: list[dict[str, Any]]


def _normalize_status(v: str) -> str:
    v = v.strip().lower()
    if v in ("paid", "confirmed", "success", "completed"):
        return "paid"
    if v in ("failed", "refused", "not_found"):
        return "failed"
    return v


def run_reconciliation(store: PaymentStore, biller_name: str, records: list[dict]) -> dict:
    # validate first (invalid file => no changes)
    if not isinstance(records, list):
        raise TypeError("records must be a list")
    cleaned = []
    seen = set()
    for i, r in enumerate(records):
        if not isinstance(r, dict):
            raise TypeError(f"record {i} is not an object")
        ref = r.get("reference")
        status = r.get("status")
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError(f"record {i} missing reference")
        if not isinstance(status, str) or not status.strip():
            raise ValueError(f"record {i} missing status")
        if ref in seen:
            raise ValueError(f"duplicate reference {ref}")
        seen.add(ref)
        cleaned.append({"reference": ref.strip(), "status": _normalize_status(status)})

    by_ref = {r["reference"]: r for r in cleaned}
    paylink = [p for p in store.list() if p.biller_name.lower() == biller_name.lower()]
    paylink_by_ref = {p.reference: p for p in paylink}

    differences = []
    resolved = []
    matched = 0

    # check settlement rows
    for ref, rec in by_ref.items():
        p = paylink_by_ref.get(ref)
        if p is None:
            differences.append({"reference": ref, "kind": "SETTLEMENT_ONLY", "details": "Reference not found in PayLink"})
            continue

        if p.status == "COMPLETED" and rec["status"] == "paid":
            matched += 1
            continue

        # HARD CASE 7: biller paid but PayLink marked Failed/Refunded -> flag, NO money move
        # (real flow may end as REFUNDED after a failed+refund; both mean PayLink did not complete)
        if p.status in ("FAILED", "REFUNDED") and rec["status"] == "paid":
            differences.append({
                "reference": ref,
                "kind": "BILLER_PAID_BUT_PAYLINK_FAILED",
                "details": "Settlement shows paid but PayLink marked Failed/Refunded. Flagged for support review.",
                "paylink_status": p.status,
                "settlement_status": rec["status"],
            })
            continue

        # Unknown resolved by settlement
        if p.status == "UNKNOWN" and rec["status"] == "paid":
            p.history.append("RECONCILIATION: present in settlement -> COMPLETED")
            p.status = "COMPLETED"
            p.held = False
            resolved.append({"reference": ref, "action": "UNKNOWN_TO_COMPLETED"})
            continue

        if p.status == "UNKNOWN" and rec["status"] != "paid":
            p.history.append("RECONCILIATION: not paid in settlement -> FAILED/REFUNDED")
            p.status = "FAILED"
            p.failure_reason = "not_in_settlement_as_paid"
            p.history.append("REFUNDED: hold released after reconciliation")
            p.status = "REFUNDED"
            p.held = False
            resolved.append({"reference": ref, "action": "UNKNOWN_TO_FAILED_REFUNDED"})
            continue

        differences.append({
            "reference": ref,
            "kind": "STATUS_MISMATCH",
            "details": "Statuses do not match",
            "paylink_status": p.status,
            "settlement_status": rec["status"],
        })

    # PayLink completed but missing in settlement
    for ref, p in paylink_by_ref.items():
        if p.status == "COMPLETED" and ref not in by_ref:
            differences.append({
                "reference": ref,
                "kind": "PAYLINK_COMPLETED_MISSING_AT_BILLER",
                "details": "PayLink completed but missing from settlement file",
                "paylink_status": p.status,
                "settlement_status": None,
            })
        if p.status == "UNKNOWN" and ref not in by_ref:
            p.history.append("RECONCILIATION: missing from settlement -> FAILED/REFUNDED")
            p.status = "FAILED"
            p.failure_reason = "missing_from_settlement"
            p.history.append("REFUNDED: hold released after reconciliation")
            p.status = "REFUNDED"
            p.held = False
            resolved.append({"reference": ref, "action": "UNKNOWN_TO_FAILED_REFUNDED"})

    return {"matched": matched, "differences": differences, "resolved": resolved, "total_settlement_records": len(cleaned)}


@router.post("/reconciliation/run")
def reconcile(payload: ReconcileIn, store: Annotated[PaymentStore, Depends(get_payment_store)]):
    try:
        report = run_reconciliation(store, payload.biller_name, payload.records)
    except ValueError as e:
        # invalid file: no changes were made because we validated first
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"biller_name": payload.biller_name, "business_date": payload.business_date, **report}


@router.get("/reports/daily-totals")
def daily_totals(date: str, store: Annotated[PaymentStore, Depends(get_payment_store)]):
    # simple daily totals (US-27). Filter by created_at date (YYYY-MM-DD).
    payments = [p for p in store.list() if p.created_at == date]
    completed = [p for p in payments if p.status == "COMPLETED"]
    failed = [p for p in payments if p.status in ("FAILED", "REFUNDED")]
    fees = sum((p.fee_amount for p in completed), Decimal("0.00"))
    value = sum((p.total_amount for p in completed), Decimal("0.00"))
    failures_by_biller: dict[str, int] = {}
    for p in failed:
        failures_by_biller[p.biller_name] = failures_by_biller.get(p.biller_name, 0) + 1
    return {
        "date": date,
        "payments_count": len(completed),
        "payments_value": str(value),
        "fees_earned": str(fees),
        "commissions_paid": "0.00",
        "failures_count": len(failed),
        "failures_by_biller": failures_by_biller,
    }
