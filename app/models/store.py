from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.permissions import StoreRole
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import MembershipStatus, QRCodeStatus, QueueResetPolicy, StoreStatus
from app.utils.time import default_opening_hours

if TYPE_CHECKING:
    from app.models.business import Business
    from app.models.queue import QueueTicket
    from app.models.table import RestaurantTable
    from app.models.user import User


class Store(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "stores"
    __table_args__ = (
        UniqueConstraint("business_id", "store_code", name="uq_stores_business_code"),
        Index("ix_stores_business_id", "business_id"),
        Index("ix_stores_business_status", "business_id", "status"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    store_code: Mapped[str] = mapped_column(String(32), nullable=False)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6), nullable=True)
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="UTC", server_default="UTC"
    )
    opening_hours: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=default_opening_hours,
    )
    status: Mapped[StoreStatus] = mapped_column(
        SAEnum(StoreStatus, native_enum=False, length=24),
        nullable=False,
        default=StoreStatus.OPEN,
        server_default=StoreStatus.OPEN.value,
    )

    business: Mapped[Business] = relationship(back_populates="stores")
    members: Mapped[list[StoreMember]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    settings: Mapped[StoreSettings | None] = relationship(
        back_populates="store",
        uselist=False,
        cascade="all, delete-orphan",
    )
    qr_codes: Mapped[list[StoreQRCode]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    tables: Mapped[list[RestaurantTable]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )
    tickets: Mapped[list[QueueTicket]] = relationship(
        back_populates="store",
        cascade="all, delete-orphan",
    )


class StoreMember(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "store_members"
    __table_args__ = (
        UniqueConstraint("store_id", "user_id", name="uq_store_members_store_user"),
        Index("ix_store_members_store_id", "store_id"),
        Index("ix_store_members_user_id", "user_id"),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[StoreRole] = mapped_column(
        SAEnum(StoreRole, native_enum=False, length=32),
        nullable=False,
    )
    status: Mapped[MembershipStatus] = mapped_column(
        SAEnum(MembershipStatus, native_enum=False, length=24),
        nullable=False,
        default=MembershipStatus.ACTIVE,
        server_default=MembershipStatus.ACTIVE.value,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    store: Mapped[Store] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="store_memberships")


class StoreSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "store_settings"
    __table_args__ = (
        CheckConstraint("maximum_queue_size > 0", name="max_queue_size_positive"),
        CheckConstraint("default_estimated_wait_minutes > 0", name="default_wait_positive"),
        CheckConstraint("auto_expire_minutes > 0", name="auto_expire_positive"),
        CheckConstraint("auto_recall_minutes > 0", name="auto_recall_positive"),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    maximum_queue_size: Mapped[int] = mapped_column(
        Integer, nullable=False, default=50, server_default="50"
    )
    default_estimated_wait_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    allow_customer_cancellation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    require_customer_phone: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    require_customer_name: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    allow_guest_queue: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    notification_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    notify_on_join: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sound_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    queue_prefix: Mapped[str] = mapped_column(
        String(8), nullable=False, default="A", server_default="A"
    )
    queue_reset_policy: Mapped[QueueResetPolicy] = mapped_column(
        SAEnum(QueueResetPolicy, native_enum=False, length=16),
        nullable=False,
        default=QueueResetPolicy.DAILY,
        server_default=QueueResetPolicy.DAILY.value,
    )
    auto_expire_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=15, server_default="15"
    )
    auto_recall_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    show_estimated_wait: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    show_groups_ahead: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    welcome_message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="Welcome! Track your live spot in line right here.",
        server_default="Welcome! Track your live spot in line right here.",
    )
    ready_message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="Your table is ready—please check in with the host desk.",
        server_default="Your table is ready—please check in with the host desk.",
    )

    store: Mapped[Store] = relationship(back_populates="settings")


class StoreQRCode(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "store_qr_codes"
    __table_args__ = (
        Index("ix_store_qr_codes_store_id", "store_id"),
        Index(
            "uq_store_qr_codes_one_live_per_store",
            "store_id",
            unique=True,
            postgresql_where=text("status IN ('ACTIVE', 'PAUSED')"),
        ),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    encrypted_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[QRCodeStatus] = mapped_column(
        SAEnum(QRCodeStatus, native_enum=False, length=16),
        nullable=False,
        default=QRCodeStatus.ACTIVE,
        server_default=QRCodeStatus.ACTIVE.value,
    )
    scans_today: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_scans: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    scans_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    store: Mapped[Store] = relationship(back_populates="qr_codes")
