from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.billers.config import default_biller_configs
from app.billers.factory import BillerAdapterFactory
from app.billers.store import BillerCatalogStore, get_catalog_store
from app.fees.service import calculate_fee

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
    agent_id: int | None = None


class PayBillResponse(BaseModel):
    reference: str
    status: str
    held: bool
    message: str
    retry_schedule_seconds: list[int]


def get_biller_factory() -> BillerAdapterFactory:
    return BillerAdapterFactory(default_biller_configs())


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

    try:
        fee_amount = calculate_fee(biller.name, payload.bill_amount)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No fee rule configured for '{biller.name}'",
        ) from exc

    service = PaymentService(store)
    outcome = service.pay(
        adapter=adapter,
        reference=payload.reference,
        idempotency_key=payload.idempotency_key,
        customer_id=payload.customer_id,
        biller_name=biller.name,
        account_ref=payload.account_ref,
        bill_amount=payload.bill_amount,
        fee_amount=fee_amount,
        agent_id=payload.agent_id,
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