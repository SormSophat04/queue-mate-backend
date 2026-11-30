from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import BillingInterval, SubscriptionStatus, SubscriptionTier

if TYPE_CHECKING:
    from app.models.business import Business


class SubscriptionPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "subscription_plans"
    __table_args__ = (
        CheckConstraint("price >= 0", name="plan_price_non_negative"),
        CheckConstraint("yearly_price >= 0", name="plan_yearly_price_non_negative"),
        CheckConstraint("maximum_stores >= 1", name="plan_max_stores_positive"),
        CheckConstraint("maximum_employees >= 1", name="plan_max_employees_positive"),
        CheckConstraint("maximum_monthly_tickets >= 1", name="plan_max_tickets_positive"),
    )

    tier: Mapped[SubscriptionTier] = mapped_column(
        SAEnum(SubscriptionTier, native_enum=False, length=24),
        nullable=False,
        unique=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal("0.00"))
    yearly_price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("0.00")
    )
    billing_interval: Mapped[BillingInterval] = mapped_column(
        SAEnum(BillingInterval, native_enum=False, length=16),
        nullable=False,
        default=BillingInterval.MONTHLY,
        server_default=BillingInterval.MONTHLY.value,
    )
    maximum_stores: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    maximum_employees: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    maximum_monthly_tickets: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    features: Mapped[list[Any] | dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    is_popular: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    business_subscriptions: Mapped[list[BusinessSubscription]] = relationship(back_populates="plan")


class BusinessSubscription(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "business_subscriptions"
    __table_args__ = (Index("ix_business_subscriptions_business_status", "business_id", "status"),)

    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    subscription_plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("subscription_plans.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[SubscriptionStatus] = mapped_column(
        SAEnum(SubscriptionStatus, native_enum=False, length=24),
        nullable=False,
        default=SubscriptionStatus.ACTIVE,
        server_default=SubscriptionStatus.ACTIVE.value,
    )
    billing_interval: Mapped[BillingInterval] = mapped_column(
        SAEnum(BillingInterval, native_enum=False, length=16),
        nullable=False,
        default=BillingInterval.MONTHLY,
        server_default=BillingInterval.MONTHLY.value,
    )
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    business: Mapped[Business] = relationship(back_populates="subscriptions")
    plan: Mapped[SubscriptionPlan] = relationship(back_populates="business_subscriptions")
