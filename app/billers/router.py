from fastapi import APIRouter, Depends, Header, HTTPException, status
from .store import BillerCatalogStore, get_catalog_store

from .schemas import (
    BillerCreate,
    BillerListItem,
    BillerOut,
    BillerServiceCreate,
    BillerServiceOut,
    BillerServiceUpdate,
    BillerUpdate,
)


router = APIRouter()


def require_admin(
    x_user_role: str = Header(default="customer", alias="X-User-Role")
):
    if x_user_role.strip().lower() != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required"
        )

    return x_user_role


# Customer endpoints

@router.get("/billers", response_model=list[BillerListItem])
def list_billers(
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    result = []
    billers = store.list_billers(active_only=True)

    for biller in billers:
        service_types = []

        for service in biller.services:
            if service.active:
                service_types.append(service.service_type)

        result.append({
            "id": biller.id,
            "name": biller.name,
            "active": biller.active,
            "service_types": service_types,
        })

    return result


@router.get("/billers/{biller_id}", response_model=BillerOut)
def get_biller(
    biller_id: int,
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    biller = store.get_active_biller(biller_id)

    if biller is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Biller not found"
        )

    active_services = []

    for service in biller.services:
        if service.active:
            active_services.append(service)

    return {
        "id": biller.id,
        "name": biller.name,
        "protocol": biller.protocol,
        "active": biller.active,
        "services": active_services,
    }


# Admin endpoints

@router.get(
    "/admin/billers",
    response_model=list[BillerOut],
    dependencies=[Depends(require_admin)]
)
def admin_list_billers(
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    return store.list_billers(active_only=False)


@router.post(
    "/admin/billers",
    response_model=BillerOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)]
)
def create_biller(
    payload: BillerCreate,
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    try:
        services = []

        for service in payload.services:
            services.append(service.model_dump())

        return store.create_biller(
            name=payload.name,
            protocol=payload.protocol,
            active=payload.active,
            services=services
        )

    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error)
        ) from error


@router.patch(
    "/admin/billers/{biller_id}",
    response_model=BillerOut,
    dependencies=[Depends(require_admin)]
)
def update_biller(
    biller_id: int,
    payload: BillerUpdate,
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    try:
        data = payload.model_dump(exclude_none=True)
        return store.update_biller(biller_id, **data)

    except KeyError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Biller not found"
        ) from error

    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error)
        ) from error


@router.post(
    "/admin/billers/{biller_id}/disable",
    response_model=BillerOut,
    dependencies=[Depends(require_admin)]
)
def disable_biller(
    biller_id: int,
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    try:
        return store.disable_biller(biller_id)

    except KeyError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Biller not found"
        ) from error


@router.post(
    "/admin/billers/{biller_id}/services",
    response_model=BillerServiceOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)]
)
def add_service(
    biller_id: int,
    payload: BillerServiceCreate,
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    try:
        return store.add_service(biller_id, payload.model_dump())

    except KeyError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Biller not found"
        ) from error


@router.patch(
    "/admin/billers/{biller_id}/services/{service_id}",
    response_model=BillerServiceOut,
    dependencies=[Depends(require_admin)]
)
def update_service(
    biller_id: int,
    service_id: int,
    payload: BillerServiceUpdate,
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    try:
        data = payload.model_dump(exclude_none=True)

        return store.update_service(biller_id, service_id, data)

    except KeyError as error:
        if "biller" in str(error):
            detail = "Biller not found"
        else:
            detail = "Service not found"

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=detail
        ) from error

    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error)
        ) from error


@router.post(
    "/admin/billers/{biller_id}/services/{service_id}/disable",
    response_model=BillerServiceOut,
    dependencies=[Depends(require_admin)]
)
def disable_service(
    biller_id: int,
    service_id: int,
    store: BillerCatalogStore = Depends(get_catalog_store)
):
    try:
        return store.disable_service(biller_id, service_id)

    except KeyError as error:
        if "biller" in str(error):
            detail = "Biller not found"
        else:
            detail = "Service not found"

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=detail
        ) from error
