from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ServiceFieldSchema(BaseModel):
    name: str = Field(..., min_length=1, description="Machine field name, e.g. meter_number")
    label: str = Field(..., min_length=1, description="Human label shown to the customer")
    validation_regex: str | None = None


class FeeRuleSchema(BaseModel):
    fee_type: str = Field(..., description="FIXED, PERCENTAGE, or TIERED")
    fixed_amount: Decimal | None = None
    percentage: Decimal | None = None
    minimum_fee: Decimal | None = None
    tier_threshold: Decimal | None = None
    tier_low_fee: Decimal | None = None
    tier_high_fee: Decimal | None = None


class BillerServiceCreate(BaseModel):
    service_type: str = Field(..., min_length=1)
    required_fields: list[ServiceFieldSchema] = Field(..., min_length=1)
    min_amount: Decimal = Field(..., gt=Decimal(0))
    max_amount: Decimal = Field(..., gt=Decimal(0))
    active: bool = True

    @field_validator("min_amount", "max_amount")
    @classmethod
    def money_two_decimals(cls, v: Decimal) -> Decimal:
        # force exact decimal with at most 2 decimal places
        if v != v.quantize(Decimal("0.01")):
            raise ValueError("amount must have at most 2 decimal places")
        return v

    @field_validator("max_amount")
    @classmethod
    def max_gte_min(cls, v: Decimal, info):
        min_amount = info.data.get("min_amount")
        if min_amount is not None and v < min_amount:
            raise ValueError("max_amount must be >= min_amount")
        return v


class BillerServiceUpdate(BaseModel):
    service_type: str | None = Field(None, min_length=1)
    required_fields: list[ServiceFieldSchema] | None = Field(None, min_length=1)
    min_amount: Decimal | None = Field(None, gt=Decimal(0))
    max_amount: Decimal | None = Field(None, gt=Decimal(0))
    active: bool | None = None

    @field_validator("min_amount", "max_amount")
    @classmethod
    def money_two_decimals(cls, v: Decimal | None) -> Decimal | None:
        if v is None:
            return v
        if v != v.quantize(Decimal("0.01")):
            raise ValueError("amount must have at most 2 decimal places")
        return v


class BillerServiceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    biller_id: int
    service_type: str
    required_fields: list[ServiceFieldSchema]
    min_amount: Decimal
    max_amount: Decimal
    active: bool


class BillerCreate(BaseModel):
    name: str = Field(..., min_length=1)
    protocol: str = Field("REST_JSON", description="REST_JSON, SOAP_XML, ASYNC_JSON, BATCH_CSV")
    active: bool = True
    services: list[BillerServiceCreate] = Field(default_factory=list)


class BillerUpdate(BaseModel):
    name: str | None = Field(None, min_length=1)
    protocol: str | None = None
    active: bool | None = None


class BillerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    protocol: str
    active: bool
    services: list[BillerServiceOut] = Field(default_factory=list)


class BillerListItem(BaseModel):
    """Compact view used by the customer-facing biller list (US-07)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    active: bool
    service_types: list[str]
