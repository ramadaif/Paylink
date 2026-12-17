from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from threading import Lock


@dataclass
class ServiceField:
    name: str
    label: str
    validation_regex: str | None = None


@dataclass
class BillerService:
    id: int
    biller_id: int
    service_type: str
    required_fields: list[ServiceField]
    min_amount: Decimal
    max_amount: Decimal
    active: bool = True


@dataclass
class Biller:
    id: int
    name: str
    protocol: str = "REST_JSON"
    active: bool = True
    services: list[BillerService] = field(default_factory=list)


class BillerCatalogStore:
    """In-memory biller catalog.

    This keeps Phase 2 biller-catalog/admin work self-contained. It can be
    replaced with a DB-backed repository later without changing the router.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._billers: dict[int, Biller] = {}
        self._next_biller_id = 1
        self._next_service_id = 1
        self._seed()

    def _seed(self) -> None:
        # Seed the three mock billers named in the brief so the catalog is usable
        # out of the box. Admins can still edit/disable them.
        self.create_biller(
            name="ElectroCo",
            protocol="REST_JSON",
            active=True,
            services=[
                {
                    "service_type": "ELECTRICITY",
                    "required_fields": [
                        {"name": "meter_number", "label": "Meter number", "validation_regex": r"^\d{6,12}$"}
                    ],
                    "min_amount": Decimal("5.00"),
                    "max_amount": Decimal("10000.00"),
                    "active": True,
                }
            ],
        )
        self.create_biller(
            name="AquaCo",
            protocol="SOAP_XML",
            active=True,
            services=[
                {
                    "service_type": "WATER",
                    "required_fields": [
                        {"name": "account_number", "label": "Account number", "validation_regex": r"^\d{6,12}$"}
                    ],
                    "min_amount": Decimal("5.00"),
                    "max_amount": Decimal("10000.00"),
                    "active": True,
                }
            ],
        )
        self.create_biller(
            name="TopUpNet",
            protocol="ASYNC_JSON",
            active=True,
            services=[
                {
                    "service_type": "MOBILE_TOPUP",
                    "required_fields": [
                        {"name": "phone_number", "label": "Phone number", "validation_regex": r"^01\d{9}$"}
                    ],
                    "min_amount": Decimal("5.00"),
                    "max_amount": Decimal("10000.00"),
                    "active": True,
                }
            ],
        )

    # ---- helpers ----

    def _new_biller_id(self) -> int:
        bid = self._next_biller_id
        self._next_biller_id += 1
        return bid

    def _new_service_id(self) -> int:
        sid = self._next_service_id
        self._next_service_id += 1
        return sid

    def _build_service(self, biller_id: int, data: dict) -> BillerService:
        return BillerService(
            id=self._new_service_id(),
            biller_id=biller_id,
            service_type=data["service_type"],
            required_fields=[ServiceField(**f) for f in data["required_fields"]],
            min_amount=Decimal(str(data["min_amount"])),
            max_amount=Decimal(str(data["max_amount"])),
            active=data.get("active", True),
        )

    # ---- queries ----

    def list_billers(self, *, active_only: bool = False) -> list[Biller]:
        with self._lock:
            billers = list(self._billers.values())
        if active_only:
            billers = [b for b in billers if b.active]
        # stable ordering for predictable responses/tests
        billers.sort(key=lambda b: b.id)
        return billers

    def get_biller(self, biller_id: int) -> Biller | None:
        with self._lock:
            return self._billers.get(biller_id)

    def get_active_biller(self, biller_id: int) -> Biller | None:
        biller = self.get_biller(biller_id)
        if biller is None or not biller.active:
            return None
        return biller

    # ---- mutations ----

    def create_biller(self, *, name: str, protocol: str, active: bool, services: list[dict]) -> Biller:
        with self._lock:
            if any(b.name.lower() == name.lower() for b in self._billers.values()):
                raise ValueError("biller name already exists")
            biller = Biller(id=self._new_biller_id(), name=name, protocol=protocol, active=active, services=[])
            for svc in services:
                biller.services.append(self._build_service(biller.id, svc))
            self._billers[biller.id] = biller
            return biller

    def update_biller(self, biller_id: int, *, name: str | None = None, protocol: str | None = None, active: bool | None = None) -> Biller:
        with self._lock:
            biller = self._billers.get(biller_id)
            if biller is None:
                raise KeyError("biller not found")
            if name is not None:
                if any(b.id != biller_id and b.name.lower() == name.lower() for b in self._billers.values()):
                    raise ValueError("biller name already exists")
                biller.name = name
            if protocol is not None:
                biller.protocol = protocol
            if active is not None:
                biller.active = active
            return biller

    def disable_biller(self, biller_id: int) -> Biller:
        # Disable keeps the biller and its history; it just becomes unavailable
        # for new payments and disappears from the customer-facing active list.
        return self.update_biller(biller_id, active=False)

    def add_service(self, biller_id: int, data: dict) -> BillerService:
        with self._lock:
            biller = self._billers.get(biller_id)
            if biller is None:
                raise KeyError("biller not found")
            service = self._build_service(biller_id, data)
            biller.services.append(service)
            return service

    def update_service(self, biller_id: int, service_id: int, data: dict) -> BillerService:
        with self._lock:
            biller = self._billers.get(biller_id)
            if biller is None:
                raise KeyError("biller not found")
            for idx, svc in enumerate(biller.services):
                if svc.id == service_id:
                    if "service_type" in data and data["service_type"] is not None:
                        svc.service_type = data["service_type"]
                    if "required_fields" in data and data["required_fields"] is not None:
                        svc.required_fields = [ServiceField(**f) for f in data["required_fields"]]
                    if "min_amount" in data and data["min_amount"] is not None:
                        svc.min_amount = Decimal(str(data["min_amount"]))
                    if "max_amount" in data and data["max_amount"] is not None:
                        svc.max_amount = Decimal(str(data["max_amount"]))
                    if "active" in data and data["active"] is not None:
                        svc.active = data["active"]
                    if svc.max_amount < svc.min_amount:
                        raise ValueError("max_amount must be >= min_amount")
                    biller.services[idx] = svc
                    return svc
            raise KeyError("service not found")

    def disable_service(self, biller_id: int, service_id: int) -> BillerService:
        return self.update_service(biller_id, service_id, {"active": False})


# Module-level singleton used by the API. Tests can replace/reset it.
catalog_store = BillerCatalogStore()


def get_catalog_store() -> BillerCatalogStore:
    return catalog_store


def reset_catalog_store() -> BillerCatalogStore:
    global catalog_store
    catalog_store = BillerCatalogStore()
    return catalog_store
