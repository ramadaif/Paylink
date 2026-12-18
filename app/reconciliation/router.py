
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
    try:
        report = run_reconciliation(
            store=store,
            biller_name=payload.biller_name,
            business_date=payload.business_date,
            raw_records=payload.records,
        )
    except ReconciliationError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    differences = []

    for difference in report.differences:
        differences.append(DifferenceOut(**difference.__dict__))

    return ReconcileResponse(
        biller_name=report.biller_name,
        business_date=report.business_date,
        total_settlement_records=report.total_settlement_records,
        matched=report.matched,
        differences=differences,
        resolved=report.resolved,
    )


@router.get("/reports/daily-totals")
def daily_totals(
    date: str,
    store: Annotated[PaymentStore, Depends(get_payment_store)],
):
    payments = []

    for payment in store.list_payments():
        if payment.created_at.date().isoformat() == date:
            payments.append(payment)

    completed = []
    failed = []

    for payment in payments:
        if payment.status.value == "COMPLETED":
            completed.append(payment)
        elif payment.status.value in {"FAILED", "REFUNDED"}:
            failed.append(payment)

    fees_earned = Decimal("0.00")
    total_value = Decimal("0.00")

    for payment in completed:
        fees_earned += payment.fee_amount
        total_value += payment.total_amount

    failures_by_biller = {}

    for payment in failed:
        biller = payment.biller_name

        if biller in failures_by_biller:
            failures_by_biller[biller] += 1
        else:
            failures_by_biller[biller] = 1

    return {
        "date": date,
        "payments_count": len(completed),
        "payments_value": str(total_value),
        "fees_earned": str(fees_earned),
        "commissions_paid": "0.00",
        "failures_count": len(failed),
        "failures_by_biller": failures_by_biller,
    }
