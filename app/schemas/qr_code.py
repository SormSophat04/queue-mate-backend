from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.models.enums import QRCodeStatus, StoreStatus
from app.schemas.common import ORMModel


class StoreQRCodeResponse(ORMModel):
    id: uuid.UUID
    store_id: uuid.UUID
    status: QRCodeStatus
    public_url: str
    scans_today: int
    total_scans: int
    generated_at: datetime
    revoked_at: datetime | None = None
    created_at: datetime


class StoreQRCodeStatusUpdate(BaseModel):
    status: QRCodeStatus


class PublicQRResolutionResponse(BaseModel):
    store_name: str
    store_code: str
    store_status: StoreStatus
    address: str | None = None
    city: str | None = None
    business_name: str
    brand_color: str
    logo_text: str
    logo_url: str | None = None
    accepting_queue: bool
    waiting_groups: int
    estimated_wait_minutes: int
    require_customer_phone: bool
    require_customer_name: bool
    allow_guest_queue: bool
    show_estimated_wait: bool
    show_groups_ahead: bool
    welcome_message: str
