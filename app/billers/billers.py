from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

# ---------- simple in-memory catalog ----------

class BillerService(BaseModel):
    id: int
    service_type: str
    required_fields: list[dict]
    min_amount: Decimal
    max_amount: Decimal
    active: bool = True


class Biller(BaseModel):
    id: int
    name: str
    protocol: str = "REST_JSON"
    active: bool = True
    services: list[BillerService] = []


class BillerStore:
    def __init__(self):
        self.billers: list[Biller] = []
        self.next_biller_id = 1
        self.next_service_id = 1
        self._seed()

    def _seed(self):
        self.add_biller("ElectroCo", "REST_JSON", [
            {"service_type": "ELECTRICITY", "required_fields": [{"name": "meter_number", "label": "Meter number"}],
             "min_amount": Decimal("5.00"), "max_amount": Decimal("10000.00")}
        ])
        self.add_biller("AquaCo", "SOAP_XML", [
            {"service_type": "WATER", "required_fields": [{"name": "account_number", "label": "Account number"}],
             "min_amount": Decimal("5.00"), "max_amount": Decimal("10000.00")}
        ])
        self.add_biller("TopUpNet", "ASYNC_JSON", [
            {"service_type": "MOBILE_TOPUP", "required_fields": [{"name": "phone_number", "label": "Phone number"}],
             "min_amount": Decimal("5.00"), "max_amount": Decimal("10000.00")}
        ])

    def add_biller(self, name: str, protocol: str, services: list[dict], active: bool = True) -> Biller:
        biller = Biller(id=self.next_biller_id, name=name, protocol=protocol, active=active, services=[])
        self.next_biller_id += 1
        for s in services:
            service = BillerService(
                id=self.next_service_id,
                service_type=s["service_type"],
                required_fields=s["required_fields"],
                min_amount=Decimal(str(s["min_amount"])),
                max_amount=Decimal(str(s["max_amount"])),
                active=s.get("active", True),
            )
            biller.services.append(service)
            self.next_service_id += 1
        self.billers.append(biller)
        return biller

    def get(self, biller_id: int) -> Biller | None:
        for b in self.billers:
            if b.id == biller_id:
                return b
        return None

    def list(self, active_only: bool = False) -> list[Biller]:
        if active_only:
            return [b for b in self.billers if b.active]
        return list(self.billers)


store = BillerStore()


def get_biller_store() -> BillerStore:
    return store


def reset_biller_store() -> BillerStore:
    global store
    store = BillerStore()
    return store


# ---------- API ----------

router = APIRouter()


def require_admin(x_user_role: str = Header(default="customer", alias="X-User-Role")):
    if x_user_role.strip().lower() != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")


class ServiceIn(BaseModel):
    service_type: str
    required_fields: list[dict]
    min_amount: Decimal = Field(gt=0)
    max_amount: Decimal = Field(gt=0)


class BillerIn(BaseModel):
    name: str
    protocol: str = "REST_JSON"
    active: bool = True
    services: list[ServiceIn] = []


class BillerUpdate(BaseModel):
    name: str | None = None
    protocol: str | None = None
    active: bool | None = None


@router.get("/billers")
def list_billers(store: Annotated[BillerStore, Depends(get_biller_store)]):
    # US-07: show active billers and service types
    result = []
    for b in store.list(active_only=True):
        result.append({
            "id": b.id,
            "name": b.name,
            "active": b.active,
            "service_types": [s.service_type for s in b.services if s.active],
        })
    return result


@router.get("/billers/{biller_id}")
def get_biller(biller_id: int, store: Annotated[BillerStore, Depends(get_biller_store)]):
    b = store.get(biller_id)
    if b is None or not b.active:
        raise HTTPException(status_code=404, detail="Biller not found")
    return {
        "id": b.id,
        "name": b.name,
        "protocol": b.protocol,
        "active": b.active,
        "services": [s.model_dump() for s in b.services if s.active],
    }


@router.get("/admin/billers", dependencies=[Depends(require_admin)])
def admin_list_billers(store: Annotated[BillerStore, Depends(get_biller_store)]):
    return [b.model_dump() for b in store.list(active_only=False)]


@router.post("/admin/billers", status_code=201, dependencies=[Depends(require_admin)])
def create_biller(payload: BillerIn, store: Annotated[BillerStore, Depends(get_biller_store)]):
    for b in store.billers:
        if b.name.lower() == payload.name.lower():
            raise HTTPException(status_code=409, detail="biller name already exists")
    return store.add_biller(payload.name, payload.protocol, [s.model_dump() for s in payload.services], payload.active).model_dump()


@router.patch("/admin/billers/{biller_id}", dependencies=[Depends(require_admin)])
def update_biller(biller_id: int, payload: BillerUpdate, store: Annotated[BillerStore, Depends(get_biller_store)]):
    b = store.get(biller_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Biller not found")
    data = payload.model_dump(exclude_none=True)
    if "name" in data:
        b.name = data["name"]
    if "protocol" in data:
        b.protocol = data["protocol"]
    if "active" in data:
        b.active = data["active"]
    return b.model_dump()


@router.post("/admin/billers/{biller_id}/disable", dependencies=[Depends(require_admin)])
def disable_biller(biller_id: int, store: Annotated[BillerStore, Depends(get_biller_store)]):
    b = store.get(biller_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Biller not found")
    b.active = False
    return b.model_dump()