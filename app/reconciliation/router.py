from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.payments.store import PaymentStore, get_payment_store

from .service import ReconciliationError, run_reconciliation

router = APIRouter()


class ReconcileRequest(BaseModel):
    biller_name: str = Field(..., min_length=1)
    business_date: str = Field(..., min_length=1)
    records: list[dict[str, Any]]


class DifferenceOut(BaseModel):
    reference: str
    kind: str
    details: str
    paylink_status: str | None = None
    settlement_status: str | None = None


class ReconcileResponse(BaseModel):
    biller_name: str
    business_date: str
    total_settlement_records: int
    matched: int
    differences: list[DifferenceOut]
    resolved: list[dict[str, Any]]


@router.post("/reconciliation/run", response_model=ReconcileResponse)
def reconcile(
    payload: ReconcileRequest,
    store: Annotated[PaymentStore, Depends(get_payment_store)],
):
    """Run reconciliation for one biller settlement file (US-26)."""
    try:
        report = run_reconciliation(
            store=store,
            biller_name=payload.biller_name,
            business_date=payload.business_date,
            raw_records=payload.records,
        )
    except ReconciliationError as exc:
        # Invalid file: stop run, no changes.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return ReconcileResponse(
        biller_name=report.biller_name,
        business_date=report.business_date,
        total_settlement_records=report.total_settlement_records,
        matched=report.matched,
        differences=[DifferenceOut(**d.__dict__) for d in report.differences],
        resolved=report.resolved,
    )


@router.get("/reports/daily-totals")
def daily_totals(
    date: str,
    store: Annotated[PaymentStore, Depends(get_payment_store)],
):
    """Daily totals for admin dashboard (US-27)."""
    # Simple filter by created_at date (YYYY-MM-DD).
    payments = [p for p in store.list_payments() if p.created_at.date().isoformat() == date]

    completed = [p for p in payments if p.status.value == "COMPLETED"]
    failed = [p for p in payments if p.status.value in {"FAILED", "REFUNDED"}]

    fees_earned = sum((p.fee_amount for p in completed), start=Decimal("0.00"))
    total_value = sum((p.total_amount for p in completed), start=Decimal("0.00"))

    failures_by_biller: dict[str, int] = {}
    for p in failed:
        failures_by_biller[p.biller_name] = failures_by_biller.get(p.biller_name, 0) + 1

    return {
        "date": date,
        "payments_count": len(completed),
        "payments_value": str(total_value),
        "fees_earned": str(fees_earned),
        "commissions_paid": "0.00",  # commission tracking is handled in Wallet/Payments; reported here when available
        "failures_count": len(failed),
        "failures_by_biller": failures_by_biller,
    }
