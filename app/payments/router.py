from __future__ import annotations

import os
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.billers.factory import BillerAdapterFactory, BillerConfig
from app.billers.store import BillerCatalogStore, get_catalog_store

from .service import PaymentProcessingError, PaymentService
from .store import PaymentStore, get_payment_store

router = APIRouter()


class PayBillRequest(BaseModel):
    reference: str = Field(..., min_length=1)
    idempotency_key: str = Field(..., min_length=1)
    customer_id: int = 1
    biller_name: str = Field(..., min_length=1)
    account_ref: str = Field(..., min_length=1)
    bill_amount: Decimal = Field(..., gt=Decimal(0))
    fee_amount: Decimal = Field(..., ge=Decimal(0))


class PayBillResponse(BaseModel):
    reference: str
    status: str
    held: bool
    message: str
    retry_schedule_seconds: list[int]


def get_biller_factory() -> BillerAdapterFactory:
    # Simple default config. Can be moved to env/config later.
    electroco_url = os.getenv("ELECTROCO_BASE_URL", "http://electroco-mock:9001")
    topupnet_url = os.getenv("TOPUPNET_BASE_URL", "http://topupnet-mock:9002")
    timeout = float(os.getenv("BILLER_TIMEOUT_SECONDS", "10"))
    return BillerAdapterFactory(
        {
            "electroco": BillerConfig(name="electroco", adapter="electroco", base_url=electroco_url, timeout_seconds=timeout),
            "topupnet": BillerConfig(name="topupnet", adapter="topupnet", base_url=topupnet_url, timeout_seconds=timeout),
        }
    )


@router.post("/payments/pay-bill", response_model=PayBillResponse)
def pay_bill(
    payload: PayBillRequest,
    store: Annotated[PaymentStore, Depends(get_payment_store)],
    catalog: Annotated[BillerCatalogStore, Depends(get_catalog_store)],
    factory: Annotated[BillerAdapterFactory, Depends(get_biller_factory)],
):
    biller = None
    for b in catalog.list_billers(active_only=True):
        if b.name.lower() == payload.biller_name.lower():
            biller = b
            break
    if biller is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Biller not found or disabled")

    try:
        adapter = factory.for_biller(biller.name)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    service = PaymentService(store)
    outcome = service.pay(
        adapter=adapter,
        reference=payload.reference,
        idempotency_key=payload.idempotency_key,
        customer_id=payload.customer_id,
        biller_name=biller.name,
        account_ref=payload.account_ref,
        bill_amount=payload.bill_amount,
        fee_amount=payload.fee_amount,
    )
    return PayBillResponse(
        reference=outcome.reference,
        status=outcome.status.value,
        held=outcome.held,
        message=outcome.message,
        retry_schedule_seconds=outcome.retry_schedule_seconds,
    )


@router.get("/payments/{reference}", response_model=PayBillResponse)
def get_payment(
    reference: str,
    store: Annotated[PaymentStore, Depends(get_payment_store)],
):
    service = PaymentService(store)
    try:
        outcome = service.get_status(reference)
    except PaymentProcessingError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return PayBillResponse(
        reference=outcome.reference,
        status=outcome.status.value,
        held=outcome.held,
        message=outcome.message,
        retry_schedule_seconds=outcome.retry_schedule_seconds,
    )


class RequeryRequest(BaseModel):
    attempt_no: int = Field(..., ge=1, le=3)


@router.post("/payments/{reference}/requery", response_model=PayBillResponse)
def requery_unknown_payment(
    reference: str,
    payload: RequeryRequest,
    store: Annotated[PaymentStore, Depends(get_payment_store)],
    catalog: Annotated[BillerCatalogStore, Depends(get_catalog_store)],
    factory: Annotated[BillerAdapterFactory, Depends(get_biller_factory)],
):
    """US-13: re-query an Unknown payment (1/5/15 minutes, max 3)."""
    service = PaymentService(store)

    record = store.get_by_reference(reference)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="payment not found")

    # Find biller config (even disabled billers can be queried for old payments).
    biller = None
    for b in catalog.list_billers(active_only=False):
        if b.name.lower() == record.biller_name.lower():
            biller = b
            break
    if biller is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Biller not found")

    try:
        adapter = factory.for_biller(biller.name)
        outcome = service.requery_unknown_payment(adapter=adapter, reference=reference, attempt_no=payload.attempt_no)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except PaymentProcessingError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return PayBillResponse(
        reference=outcome.reference,
        status=outcome.status.value,
        held=outcome.held,
        message=outcome.message,
        retry_schedule_seconds=outcome.retry_schedule_seconds,
    )


class BillerCallbackRequest(BaseModel):
    reference: str = Field(..., min_length=1)
    status: str = Field(..., min_length=1)  # success / failed


class BillerCallbackResponse(BaseModel):
    reference: str
    outcome: str
    callback_status: str
    payment_status: str | None
    held: bool | None
    note: str


@router.post("/callbacks/topupnet", response_model=BillerCallbackResponse)
def topupnet_callback(
    payload: BillerCallbackRequest,
    store: Annotated[PaymentStore, Depends(get_payment_store)],
):
    """TopUpNet async callback (US-14 / hard case 6).

    Duplicates and unknown references are logged and ignored.
    """
    log = store.apply_biller_callback(payload.reference, payload.status)
    payment = store.get_by_reference(payload.reference)
    return BillerCallbackResponse(
        reference=log.reference,
        outcome=log.outcome,
        callback_status=log.status,
        payment_status=(payment.status.value if payment else None),
        held=(payment.held if payment else None),
        note=log.note,
    )
