from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class TimeSeriesPoint(BaseModel):
    label: str
    tickets: int
    seated: int
    cancelled: int
    average_wait_minutes: float


class PeakHourPoint(BaseModel):
    hour: str
    tickets: int
    guests: int
    average_wait_minutes: float


class StoreComparisonItem(BaseModel):
    store_id: uuid.UUID
    store_name: str
    store_code: str
    total_tickets: int
    customers_served: int
    average_wait_minutes: float
    completion_rate: float
    cancellation_rate: float


class BusinessGrowthPoint(BaseModel):
    month: str
    new_businesses: int


class PlatformAnalyticsResponse(BaseModel):
    total_businesses: int
    active_businesses: int
    total_stores: int
    total_queue_tickets: int
    total_customers_served: int
    active_subscriptions: int
    average_wait_minutes: float
    subscriptions_by_tier: dict[str, int]
    business_growth: list[BusinessGrowthPoint]
    daily_volume: list[TimeSeriesPoint]


class BusinessAnalyticsResponse(BaseModel):
    business_id: uuid.UUID
    total_stores: int
    total_tickets: int
    customers_served: int
    cancelled_tickets: int
    average_waiting_time_minutes: float
    average_party_size: float
    queue_completion_rate: float
    cancellation_rate: float
    store_comparisons: list[StoreComparisonItem]
    daily_trend: list[TimeSeriesPoint]


class StoreAnalyticsResponse(BaseModel):
    store_id: uuid.UUID
    queue_volume: int
    customers_served: int
    cancelled_count: int
    skipped_count: int
    expired_count: int
    average_waiting_time_minutes: float
    average_party_size: float
    completion_rate: float
    cancellation_rate: float
    daily_trend: list[TimeSeriesPoint]
    monthly_trend: list[TimeSeriesPoint]


class StoreQueueRealtimeAnalyticsResponse(BaseModel):
    store_id: uuid.UUID
    waiting_count: int
    notified_count: int
    seated_today: int
    cancelled_today: int
    skipped_today: int
    available_tables: int
    occupied_tables: int
    reserved_tables: int
    average_current_wait_minutes: float


class AuditLogResponse(ORMModel):
    id: uuid.UUID
    business_id: uuid.UUID | None = None
    store_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    user_name: str | None = None
    user_email: str | None = None
    action: str
    resource_type: str
    resource_id: str | None = None
    metadata: dict[str, Any] = Field(validation_alias="metadata_json")
    ip_address: str | None = None
    user_agent: str | None = None
    created_at: datetime
