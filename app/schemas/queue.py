from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import (
    NotificationChannel,
    NotificationDeliveryStatus,
    NotificationType,
    QueueEventType,
    QueueStatus,
)
from app.schemas.common import ORMModel


class QueueJoinRequest(BaseModel):
    qr_token: str | None = Field(default=None, min_length=8, max_length=256)
    store_id: uuid.UUID | None = None
    customer_name: str | None = Field(default=None, max_length=120)
    customer_phone: str | None = Field(default=None, max_length=32)
    country_code: str = Field(default="+1", max_length=8)
    party_size: int = Field(ge=1, le=30)
    notes: str | None = Field(default=None, max_length=500)


class NotifyTicketRequest(BaseModel):
    reserve_table_id: uuid.UUID | None = None
    custom_message: str | None = Field(default=None, max_length=300)


class SeatTicketRequest(BaseModel):
    table_id: uuid.UUID | None = None


class TicketActionReasonRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class QueueTicketResponse(ORMModel):
    id: uuid.UUID
    store_id: uuid.UUID
    queue_date: date
    queue_number: str
    customer_name: str | None = None
    customer_phone: str | None = None
    country_code: str
    party_size: int
    notes: str | None = None
    status: QueueStatus
    customer_acknowledged: bool
    assigned_table_id: uuid.UUID | None = None
    assigned_table_number: str | None = None
    joined_at: datetime
    notified_at: datetime | None = None
    seated_at: datetime | None = None
    cancelled_at: datetime | None = None
    expired_at: datetime | None = None
    estimated_wait_minutes: int
    notification_attempts: int
    created_at: datetime
    updated_at: datetime


class QueueJoinResponse(BaseModel):
    ticket: QueueTicketResponse
    tracking_token: str
    tracking_url: str
    groups_ahead: int
    people_ahead: int
    estimated_wait_minutes: int


class StoreQueueSummary(BaseModel):
    total: int
    waiting: int
    notified: int
    seated: int
    skipped: int
    cancelled: int
    expired: int


class StoreQueueListResponse(BaseModel):
    summary: StoreQueueSummary
    tickets: list[QueueTicketResponse]


class QueueEventResponse(ORMModel):
    id: uuid.UUID
    queue_ticket_id: uuid.UUID
    event_type: QueueEventType
    previous_status: QueueStatus | None = None
    new_status: QueueStatus
    performed_by: uuid.UUID | None = None
    actor_name: str | None = None
    actor_role: str | None = None
    metadata: dict[str, Any] = Field(validation_alias="metadata_json")
    created_at: datetime


class PublicQueueEventResponse(BaseModel):
    event_type: QueueEventType
    previous_status: QueueStatus | None = None
    new_status: QueueStatus
    created_at: datetime


class PublicTicketStatusResponse(BaseModel):
    queue_number: str
    status: QueueStatus
    party_size: int
    customer_name: str | None = None
    customer_acknowledged: bool
    groups_ahead: int
    people_ahead: int
    estimated_wait_minutes: int
    estimate_basis: str
    assigned_table_number: str | None = None
    assigned_table_zone: str | None = None
    store_name: str
    store_address: str | None = None
    store_city: str | None = None
    business_name: str
    brand_color: str
    logo_text: str
    allow_customer_cancellation: bool
    show_estimated_wait: bool
    show_groups_ahead: bool
    welcome_message: str
    ready_message: str
    push_subscribed: bool
    sound_enabled: bool
    vapid_public_key: str | None = None
    joined_at: datetime
    notified_at: datetime | None = None
    seated_at: datetime | None = None
    cancelled_at: datetime | None = None
    expired_at: datetime | None = None


class PushSubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=8, max_length=255)
    auth: str = Field(min_length=8, max_length=255)


class RegisterPushSubscriptionRequest(BaseModel):
    endpoint: str = Field(min_length=16, max_length=2048)
    keys: PushSubscriptionKeys
    expiration_time: int | None = None
    sound_enabled: bool = False


class RemovePushSubscriptionRequest(BaseModel):
    endpoint: str | None = Field(default=None, max_length=2048)


class PushSubscriptionStatusResponse(BaseModel):
    subscribed: bool
    sound_enabled: bool
    endpoint_preview: str | None = None


class NotificationResponse(ORMModel):
    id: uuid.UUID
    store_id: uuid.UUID
    queue_ticket_id: uuid.UUID
    queue_number: str | None = None
    customer_name: str | None = None
    notification_type: NotificationType
    channel: NotificationChannel
    title: str
    body: str
    delivery_status: NotificationDeliveryStatus
    error_message: str | None = None
    sent_at: datetime | None = None
    created_at: datetime
