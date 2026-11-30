from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import BillingInterval, SubscriptionStatus, SubscriptionTier
from app.schemas.common import ORMModel


class SubscriptionPlanCreate(BaseModel):
    tier: SubscriptionTier
    name: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    price: Decimal = Field(ge=0)
    yearly_price: Decimal = Field(default=Decimal("0.00"), ge=0)
    billing_interval: BillingInterval = BillingInterval.MONTHLY
    maximum_stores: int = Field(ge=1, le=10000)
    maximum_employees: int = Field(ge=1, le=100000)
    maximum_monthly_tickets: int = Field(default=1000, ge=1, le=10_000_000)
    features: list[str] | dict[str, Any] = Field(default_factory=list)
    is_active: bool = True
    is_popular: bool = False


class SubscriptionPlanUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    price: Decimal | None = Field(default=None, ge=0)
    yearly_price: Decimal | None = Field(default=None, ge=0)
    billing_interval: BillingInterval | None = None
    maximum_stores: int | None = Field(default=None, ge=1, le=10000)
    maximum_employees: int | None = Field(default=None, ge=1, le=100000)
    maximum_monthly_tickets: int | None = Field(default=None, ge=1, le=10_000_000)
    features: list[str] | dict[str, Any] | None = None
    is_active: bool | None = None
    is_popular: bool | None = None


class SubscriptionPlanResponse(ORMModel):
    id: uuid.UUID
    tier: SubscriptionTier
    name: str
    description: str | None = None
    price: Decimal
    yearly_price: Decimal
    billing_interval: BillingInterval
    maximum_stores: int
    maximum_employees: int
    maximum_monthly_tickets: int
    features: list[Any] | dict[str, Any]
    is_active: bool
    is_popular: bool
    created_at: datetime
    updated_at: datetime


class BusinessSubscriptionUpdate(BaseModel):
    subscription_plan_id: uuid.UUID | None = None
    tier: SubscriptionTier | None = None
    billing_interval: BillingInterval | None = None
    status: SubscriptionStatus | None = None


class BusinessSubscriptionUsage(BaseModel):
    stores_used: int
    maximum_stores: int
    employees_used: int
    maximum_employees: int
    monthly_tickets_used: int
    maximum_monthly_tickets: int


class BusinessSubscriptionResponse(ORMModel):
    id: uuid.UUID
    business_id: uuid.UUID
    subscription_plan_id: uuid.UUID
    status: SubscriptionStatus
    billing_interval: BillingInterval
    starts_at: datetime
    expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    plan: SubscriptionPlanResponse
    usage: BusinessSubscriptionUsage
