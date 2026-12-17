from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status

from .schemas import (
    BillerCreate,
    BillerListItem,
    BillerOut,
    BillerServiceCreate,
    BillerServiceOut,
    BillerServiceUpdate,
    BillerUpdate,
)
from .store import BillerCatalogStore, get_catalog_store

router = APIRouter()


def require_admin(x_user_role: str = Header(default="customer", alias="X-User-Role")) -> str:
    """Only admins can manage billers (US-06)."""
    if x_user_role.strip().lower() != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
    return x_user_role


# ---------- Customer endpoints (US-07) ----------

@router.get("/billers", response_model=list[BillerListItem])
def list_billers(store: Annotated[BillerCatalogStore, Depends(get_catalog_store)]):
    """List active billers and their service types."""
    result = []
    for biller in store.list_billers(active_only=True):
        service_types = [s.service_type for s in biller.services if s.active]
        result.append(
            {
                "id": biller.id,
                "name": biller.name,
                "active": biller.active,
                "service_types": service_types,
            }
        )
    return result


@router.get("/billers/{biller_id}", response_model=BillerOut)
def get_biller(biller_id: int, store: Annotated[BillerCatalogStore, Depends(get_catalog_store)]):
    """Get one active biller with required fields and min/max amounts."""
    biller = store.get_active_biller(biller_id)
    if biller is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Biller not found")

    # Show only active services to customers.
    active_services = [s for s in biller.services if s.active]
    return {
        "id": biller.id,
        "name": biller.name,
        "protocol": biller.protocol,
        "active": biller.active,
        "services": active_services,
    }


# ---------- Admin endpoints (US-06) ----------

@router.get("/admin/billers", response_model=list[BillerOut], dependencies=[Depends(require_admin)])
def admin_list_billers(store: Annotated[BillerCatalogStore, Depends(get_catalog_store)]):
    """List all billers (including disabled)."""
    return store.list_billers(active_only=False)


@router.post(
    "/admin/billers",
    response_model=BillerOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
def create_biller(payload: BillerCreate, store: Annotated[BillerCatalogStore, Depends(get_catalog_store)]):
    try:
        return store.create_biller(
            name=payload.name,
            protocol=payload.protocol,
            active=payload.active,
            services=[s.model_dump() for s in payload.services],
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch("/admin/billers/{biller_id}", response_model=BillerOut, dependencies=[Depends(require_admin)])
def update_biller(
    biller_id: int,
    payload: BillerUpdate,
    store: Annotated[BillerCatalogStore, Depends(get_catalog_store)],
):
    try:
        return store.update_biller(biller_id, **payload.model_dump(exclude_none=True))
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Biller not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/admin/billers/{biller_id}/disable", response_model=BillerOut, dependencies=[Depends(require_admin)])
def disable_biller(biller_id: int, store: Annotated[BillerCatalogStore, Depends(get_catalog_store)]):
    """Disable a biller (keeps history, blocks new payments)."""
    try:
        return store.disable_biller(biller_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Biller not found") from exc


@router.post(
    "/admin/billers/{biller_id}/services",
    response_model=BillerServiceOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
def add_service(
    biller_id: int,
    payload: BillerServiceCreate,
    store: Annotated[BillerCatalogStore, Depends(get_catalog_store)],
):
    try:
        return store.add_service(biller_id, payload.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Biller not found") from exc


@router.patch(
    "/admin/billers/{biller_id}/services/{service_id}",
    response_model=BillerServiceOut,
    dependencies=[Depends(require_admin)],
)
def update_service(
    biller_id: int,
    service_id: int,
    payload: BillerServiceUpdate,
    store: Annotated[BillerCatalogStore, Depends(get_catalog_store)],
):
    try:
        return store.update_service(biller_id, service_id, payload.model_dump(exclude_none=True))
    except KeyError as exc:
        detail = "Biller not found" if "biller" in str(exc) else "Service not found"
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post(
    "/admin/billers/{biller_id}/services/{service_id}/disable",
    response_model=BillerServiceOut,
    dependencies=[Depends(require_admin)],
)
def disable_service(
    biller_id: int,
    service_id: int,
    store: Annotated[BillerCatalogStore, Depends(get_catalog_store)],
):
    try:
        return store.disable_service(biller_id, service_id)
    except KeyError as exc:
        detail = "Biller not found" if "biller" in str(exc) else "Service not found"
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from exc
