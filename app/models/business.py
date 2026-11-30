from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.permissions import BusinessRole
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import BusinessStatus, MembershipStatus

if TYPE_CHECKING:
    from app.models.store import Store
    from app.models.subscription import BusinessSubscription
    from app.models.user import User


def _default_notification_prefs() -> dict[str, bool]:
    return {
        "daily_summary_email": True,
        "high_wait_alert": True,
        "new_store_alert": True,
    }


class Business(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "businesses"
    __table_args__ = (Index("ix_businesses_status", "status"),)

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(180), nullable=False, unique=True, index=True)
    logo_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    logo_text: Mapped[str] = mapped_column(
        String(8), nullable=False, default="QM", server_default="QM"
    )
    brand_color: Mapped[str] = mapped_column(
        String(16), nullable=False, default="#2563eb", server_default="#2563eb"
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    industry: Mapped[str] = mapped_column(
        String(120), nullable=False, default="Restaurant & Café", server_default="Restaurant & Café"
    )
    language: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en-US", server_default="en-US"
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    notification_prefs: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=_default_notification_prefs,
    )
    status: Mapped[BusinessStatus] = mapped_column(
        SAEnum(BusinessStatus, native_enum=False, length=24),
        nullable=False,
        default=BusinessStatus.ACTIVE,
        server_default=BusinessStatus.ACTIVE.value,
    )

    members: Mapped[list[BusinessMember]] = relationship(
        back_populates="business",
        cascade="all, delete-orphan",
    )
    stores: Mapped[list[Store]] = relationship(
        back_populates="business",
        cascade="all, delete-orphan",
    )
    subscriptions: Mapped[list[BusinessSubscription]] = relationship(
        back_populates="business",
        cascade="all, delete-orphan",
    )


class BusinessMember(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "business_members"
    __table_args__ = (
        UniqueConstraint("business_id", "user_id", name="uq_business_members_business_user"),
        Index("ix_business_members_business_id", "business_id"),
        Index("ix_business_members_user_id", "user_id"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[BusinessRole] = mapped_column(
        SAEnum(BusinessRole, native_enum=False, length=32),
        nullable=False,
    )
    status: Mapped[MembershipStatus] = mapped_column(
        SAEnum(MembershipStatus, native_enum=False, length=24),
        nullable=False,
        default=MembershipStatus.ACTIVE,
        server_default=MembershipStatus.ACTIVE.value,
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    business: Mapped[Business] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="business_memberships")
