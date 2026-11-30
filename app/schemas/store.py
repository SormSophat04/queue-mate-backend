from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.enums import QueueResetPolicy, StoreStatus
from app.schemas.common import ORMModel
from app.utils.time import resolve_timezone


class OpeningHourItem(BaseModel):
    day: str = Field(min_length=2, max_length=20)
    open: str = Field(pattern=r"^\d{2}:\d{2}$")
    close: str = Field(pattern=r"^\d{2}:\d{2}$")
    is_closed: bool = False


class StoreCreate(BaseModel):
    business_id: uuid.UUID
    name: str = Field(min_length=2, max_length=160)
    store_code: str = Field(min_length=2, max_length=32)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=120)
    phone_number: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    latitude: Decimal | None = Field(default=None, ge=Decimal("-90"), le=Decimal("90"))
    longitude: Decimal | None = Field(default=None, ge=Decimal("-180"), le=Decimal("180"))
    timezone: str = Field(default="UTC", max_length=64)
    opening_hours: list[OpeningHourItem] | None = None
    initial_tables_count: int = Field(default=0, ge=0, le=50)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        resolved = resolve_timezone(value)
        if value != "UTC" and resolved.key == "UTC":
            raise ValueError(f"Unknown IANA timezone '{value}'")
        return value


class StoreUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    store_code: str | None = Field(default=None, min_length=2, max_length=32)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=120)
    phone_number: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    latitude: Decimal | None = Field(default=None, ge=Decimal("-90"), le=Decimal("90"))
    longitude: Decimal | None = Field(default=None, ge=Decimal("-180"), le=Decimal("180"))
    timezone: str | None = Field(default=None, max_length=64)
    opening_hours: list[OpeningHourItem] | None = None

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        resolved = resolve_timezone(value)
        if value != "UTC" and resolved.key == "UTC":
            raise ValueError(f"Unknown IANA timezone '{value}'")
        return value


class StoreStatusUpdate(BaseModel):
    status: StoreStatus


class StoreResponse(ORMModel):
    id: uuid.UUID
    business_id: uuid.UUID
    name: str
    store_code: str
    address: str | None = None
    city: str | None = None
    phone_number: str | None = None
    email: str | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    timezone: str
    opening_hours: list[dict[str, Any]]
    status: StoreStatus
    created_at: datetime
    updated_at: datetime


class StoreSettingsResponse(ORMModel):
    id: uuid.UUID
    store_id: uuid.UUID
    maximum_queue_size: int
    default_estimated_wait_minutes: int
    allow_customer_cancellation: bool
    require_customer_phone: bool
    require_customer_name: bool
    allow_guest_queue: bool
    notification_enabled: bool
    notify_on_join: bool
    sound_enabled: bool
    queue_prefix: str
    queue_reset_policy: QueueResetPolicy
    auto_expire_minutes: int
    auto_recall_minutes: int
    show_estimated_wait: bool
    show_groups_ahead: bool
    welcome_message: str
    ready_message: str
    created_at: datetime
    updated_at: datetime


class StoreSettingsUpdate(BaseModel):
    maximum_queue_size: int | None = Field(default=None, ge=1, le=2000)
    default_estimated_wait_minutes: int | None = Field(default=None, ge=1, le=240)
    allow_customer_cancellation: bool | None = None
    require_customer_phone: bool | None = None
    require_customer_name: bool | None = None
    allow_guest_queue: bool | None = None
    notification_enabled: bool | None = None
    notify_on_join: bool | None = None
    sound_enabled: bool | None = None
    queue_prefix: str | None = Field(
        default=None, min_length=1, max_length=4, pattern=r"^[A-Za-z0-9]+$"
    )
    queue_reset_policy: QueueResetPolicy | None = None
    auto_expire_minutes: int | None = Field(default=None, ge=1, le=240)
    auto_recall_minutes: int | None = Field(default=None, ge=1, le=120)
    show_estimated_wait: bool | None = None
    show_groups_ahead: bool | None = None
    welcome_message: str | None = Field(default=None, max_length=500)
    ready_message: str | None = Field(default=None, max_length=500)
