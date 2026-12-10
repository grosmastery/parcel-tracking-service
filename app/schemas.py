import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.phone import normalize_phone
from app.statuses import Carrier, ShipmentStatus

CARRIER_ALIASES = {
    "np": Carrier.NOVA_POSHTA,
    "novaposhta": Carrier.NOVA_POSHTA,
    "nova_poshta": Carrier.NOVA_POSHTA,
    "nova poshta": Carrier.NOVA_POSHTA,
    "nova-poshta": Carrier.NOVA_POSHTA,
    "up": Carrier.UKRPOSHTA,
    "ukrposhta": Carrier.UKRPOSHTA,
    "ukr_poshta": Carrier.UKRPOSHTA,
    "ukrpost": Carrier.UKRPOSHTA,
}


def parse_carrier(value: object) -> Carrier:
    if isinstance(value, Carrier):
        return value
    key = str(value or "").strip().lower()
    if key in CARRIER_ALIASES:
        return CARRIER_ALIASES[key]
    raise ValueError(f"Unknown carrier: {value!r}")


class ShipmentCreate(BaseModel):
    carrier: Carrier
    tracking_number: str = Field(min_length=5, max_length=64)
    order_number: str = Field(min_length=1, max_length=64)
    customer_phone: str | None = Field(default=None, max_length=32)
    customer_email: EmailStr | None = None

    @field_validator("carrier", mode="before")
    @classmethod
    def validate_carrier(cls, value: object) -> Carrier:
        return parse_carrier(value)

    @field_validator("tracking_number", "order_number", mode="before")
    @classmethod
    def strip_value(cls, value: object) -> str:
        return str(value or "").strip().replace(" ", "")

    @field_validator("customer_phone", mode="before")
    @classmethod
    def validate_phone(cls, value: object) -> str | None:
        return normalize_phone(str(value)) if value else None

    @field_validator("customer_email", mode="before")
    @classmethod
    def empty_email(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value


class StatusEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: ShipmentStatus
    carrier_status_code: str | None
    carrier_status_text: str | None
    occurred_at: datetime
    recorded_at: datetime


class ShipmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    carrier: Carrier
    tracking_number: str
    order_number: str
    customer_phone: str | None
    customer_email: str | None
    status: ShipmentStatus
    carrier_status_code: str | None
    carrier_status_text: str | None
    status_changed_at: datetime
    shipped_at: datetime | None
    at_office_since: datetime | None
    received_at: datetime | None
    returned_at: datetime | None
    reminder_sent_at: datetime | None
    return_risk: bool
    return_risk_since: datetime | None
    tracking_active: bool
    next_poll_at: datetime | None
    last_polled_at: datetime | None
    last_poll_error: str | None
    created_at: datetime


class ShipmentDetailOut(ShipmentOut):
    events: list[StatusEventOut]


class ShipmentRegistered(BaseModel):
    created: bool
    shipment: ShipmentOut


class ImportRowError(BaseModel):
    row: int
    error: str


class ImportResult(BaseModel):
    created: int
    updated: int
    failed: int
    errors: list[ImportRowError]


class AtRiskShipmentOut(ShipmentOut):
    days_at_office: float


class StatsOut(BaseModel):
    date_from: datetime
    date_to: datetime
    registered: int
    shipped: int
    delivered: int
    returned: int
    average_delivery_hours: float | None
    currently_at_office: int
    currently_at_risk: int


class NotificationSettings(BaseModel):
    notify_statuses: list[ShipmentStatus]


class WebhookDeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    shipment_id: int
    event_type: str
    status: str
    attempts: int
    next_attempt_at: datetime
    last_error: str | None
    last_response_code: int | None
    created_at: datetime
    delivered_at: datetime | None
