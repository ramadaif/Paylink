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

    def __init__(self):
        self.lock = Lock()
        self.billers = {}
        self.next_biller_id = 1
        self.next_service_id = 1
        self.seed()

    def seed(self):
        self.create_biller(
            name="ElectroCo",
            protocol="REST_JSON",
            active=True,
            services=[
                {
                    "service_type": "ELECTRICITY",
                    "required_fields": [
                        {
                            "name": "meter_number",
                            "label": "Meter number",
                            "validation_regex": r"^\d{6,12}$"
                        }
                    ],
                    "min_amount": Decimal("5.00"),
                    "max_amount": Decimal("10000.00"),
                    "active": True
                }
            ]
        )

        self.create_biller(
            name="AquaCo",
            protocol="SOAP_XML",
            active=True,
            services=[
                {
                    "service_type": "WATER",
                    "required_fields": [
                        {
                            "name": "account_number",
                            "label": "Account number",
                            "validation_regex": r"^\d{6,12}$"
                        }
                    ],
                    "min_amount": Decimal("5.00"),
                    "max_amount": Decimal("10000.00"),
                    "active": True
                }
            ]
        )

        self.create_biller(
            name="TopUpNet",
            protocol="ASYNC_JSON",
            active=True,
            services=[
                {
                    "service_type": "MOBILE_TOPUP",
                    "required_fields": [
                        {
                            "name": "phone_number",
                            "label": "Phone number",
                            "validation_regex": r"^01\d{9}$"
                        }
                    ],
                    "min_amount": Decimal("5.00"),
                    "max_amount": Decimal("10000.00"),
                    "active": True
                }
            ]
        )

    # ID generators

    def new_biller_id(self):
        biller_id = self.next_biller_id
        self.next_biller_id += 1
        return biller_id

    def new_service_id(self):
        service_id = self.next_service_id
        self.next_service_id += 1
        return service_id

    # Create a service object

    def build_service(self, biller_id, data):
        fields = []

        for item in data["required_fields"]:
            fields.append(ServiceField(**item))

        return BillerService(
            id=self.new_service_id(),
            biller_id=biller_id,
            service_type=data["service_type"],
            required_fields=fields,
            min_amount=Decimal(str(data["min_amount"])),
            max_amount=Decimal(str(data["max_amount"])),
            active=data.get("active", True)
        )

    # Get billers

    def list_billers(self, active_only=False):
        with self.lock:
            billers = list(self.billers.values())

        if active_only:
            active_billers = []

            for biller in billers:
                if biller.active:
                    active_billers.append(biller)

            billers = active_billers

        billers.sort(key=lambda biller: biller.id)
        return billers

    def get_biller(self, biller_id):
        with self.lock:
            return self.billers.get(biller_id)

    def get_active_biller(self, biller_id):
        biller = self.get_biller(biller_id)

        if biller is None or not biller.active:
            return None

        return biller

    # Create and update billers

    def create_biller(self, name, protocol, active, services):
        with self.lock:
            for biller in self.billers.values():
                if biller.name.lower() == name.lower():
                    raise ValueError("biller name already exists")

            biller = Biller(
                id=self.new_biller_id(),
                name=name,
                protocol=protocol,
                active=active
            )

            for service_data in services:
                service = self.build_service(biller.id, service_data)
                biller.services.append(service)

            self.billers[biller.id] = biller
            return biller

    def update_biller(
        self,
        biller_id,
        name=None,
        protocol=None,
        active=None
    ):
        with self.lock:
            biller = self.billers.get(biller_id)

            if biller is None:
                raise KeyError("biller not found")

            if name is not None:
                for other_biller in self.billers.values():
                    if other_biller.id != biller_id:
                        if other_biller.name.lower() == name.lower():
                            raise ValueError("biller name already exists")

                biller.name = name

            if protocol is not None:
                biller.protocol = protocol

            if active is not None:
                biller.active = active

            return biller

    def disable_biller(self, biller_id):
        return self.update_biller(biller_id, active=False)

    # Create and update services

    def add_service(self, biller_id, data):
        with self.lock:
            biller = self.billers.get(biller_id)

            if biller is None:
                raise KeyError("biller not found")

            service = self.build_service(biller_id, data)
            biller.services.append(service)

            return service

    def update_service(self, biller_id, service_id, data):
        with self.lock:
            biller = self.billers.get(biller_id)

            if biller is None:
                raise KeyError("biller not found")

            for service in biller.services:
                if service.id == service_id:

                    new_min = service.min_amount
                    new_max = service.max_amount

                    if data.get("min_amount") is not None:
                        new_min = Decimal(str(data["min_amount"]))

                    if data.get("max_amount") is not None:
                        new_max = Decimal(str(data["max_amount"]))

                    if new_max < new_min:
                        raise ValueError("max_amount must be >= min_amount")

                    if data.get("service_type") is not None:
                        service.service_type = data["service_type"]

                    if data.get("required_fields") is not None:
                        fields = []

                        for item in data["required_fields"]:
                            fields.append(ServiceField(**item))

                        service.required_fields = fields

                    service.min_amount = new_min
                    service.max_amount = new_max

                    if data.get("active") is not None:
                        service.active = data["active"]

                    return service

            raise KeyError("service not found")

    def disable_service(self, biller_id, service_id):
        return self.update_service(
            biller_id,
            service_id,
            {"active": False}
        )


# Shared catalog store

catalog_store = BillerCatalogStore()


def get_catalog_store():
    return catalog_store


def reset_catalog_store():
    global catalog_store

    catalog_store = BillerCatalogStore()
    return catalog_store
