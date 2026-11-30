from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, EmailStr, Field

from app.models.enums import BusinessStatus, SubscriptionTier
from app.schemas.common import ORMModel


class BusinessCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str | None = Field(default=None, min_length=2, max_length=160)
    logo_url: str | None = Field(default=None, max_length=1024)
    logo_text: str | None = Field(default=None, max_length=8)
    brand_color: str = Field(default="#2563eb", pattern=r"^#[0-9a-fA-F]{6}$")
    email: EmailStr
    phone_number: str | None = Field(default=None, max_length=32)
    address: str | None = Field(default=None, max_length=500)
    industry: str = Field(default="Restaurant & Café", max_length=120)
    language: str = Field(default="en-US", max_length=16)
    description: str | None = Field(default=None, max_length=2000)
    subscription_tier: SubscriptionTier = SubscriptionTier.FREE


class BusinessUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    logo_url: str | None = Field(default=None, max_length=1024)
    logo_text: str | None = Field(default=None, max_length=8)
    brand_color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    email: EmailStr | None = None
    phone_number: str | None = Field(default=None, max_length=32)
    address: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=120)
    language: str | None = Field(default=None, max_length=16)
    description: str | None = Field(default=None, max_length=2000)
    notification_prefs: dict[str, bool] | None = None


class BusinessStatusUpdate(BaseModel):
    status: BusinessStatus


class BusinessResponse(ORMModel):
    id: uuid.UUID
    name: str
    slug: str
    logo_url: str | None = None
    logo_text: str
    brand_color: str
    email: str
    phone_number: str | None = None
    address: str | None = None
    industry: str
    language: str
    description: str | None = None
    notification_prefs: dict[str, Any]
    status: BusinessStatus
    subscription_tier: SubscriptionTier | None = None
    store_count: int = 0
    created_at: datetime
    updated_at: datetime


class PlatformSettingsResponse(ORMModel):
    id: uuid.UUID
    platform_name: str
    support_email: str
    default_domain: str
    allow_self_registration: bool
    maintenance_mode: bool
    email_alerts_enabled: bool
    slack_alerts_enabled: bool
    retention_days: int
    updated_at: datetime


class PlatformSettingsUpdate(BaseModel):
    platform_name: str | None = Field(default=None, min_length=2, max_length=120)
    support_email: EmailStr | None = None
    default_domain: str | None = Field(default=None, max_length=255)
    allow_self_registration: bool | None = None
    maintenance_mode: bool | None = None
    email_alerts_enabled: bool | None = None
    slack_alerts_enabled: bool | None = None
    retention_days: int | None = Field(default=None, ge=7, le=3650)
