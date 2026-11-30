from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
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

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import QueueEventType, QueueStatus

if TYPE_CHECKING:
    from app.models.notification import Notification, TicketPushSubscription
    from app.models.store import Store
    from app.models.table import TableAssignment


class QueueCounter(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "queue_counters"
    __table_args__ = (
        UniqueConstraint(
            "store_id", "queue_date", "prefix", name="uq_queue_counters_store_date_prefix"
        ),
        CheckConstraint("last_number >= 0", name="last_number_non_negative"),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    queue_date: Mapped[date] = mapped_column(Date, nullable=False)
    prefix: Mapped[str] = mapped_column(String(8), nullable=False)
    last_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class QueueTicket(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "queue_tickets"
    __table_args__ = (
        UniqueConstraint(
            "store_id", "queue_date", "queue_number", name="uq_queue_tickets_store_date_number"
        ),
        CheckConstraint("party_size > 0", name="party_size_positive"),
        CheckConstraint("estimated_wait_minutes >= 0", name="estimated_wait_non_negative"),
        CheckConstraint("notification_attempts >= 0", name="notification_attempts_non_negative"),
        Index("ix_queue_tickets_store_status_joined", "store_id", "status", "joined_at"),
        Index("ix_queue_tickets_store_date", "store_id", "queue_date"),
        Index("ix_queue_tickets_status_notified", "status", "notified_at"),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    queue_date: Mapped[date] = mapped_column(Date, nullable=False)
    queue_number: Mapped[str] = mapped_column(String(16), nullable=False)
    customer_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    customer_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    country_code: Mapped[str] = mapped_column(
        String(8), nullable=False, default="+1", server_default="+1"
    )
    party_size: Mapped[int] = mapped_column(Integer, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    tracking_token_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    status: Mapped[QueueStatus] = mapped_column(
        SAEnum(QueueStatus, native_enum=False, length=16),
        nullable=False,
        default=QueueStatus.WAITING,
        server_default=QueueStatus.WAITING.value,
    )
    customer_acknowledged: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    seated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    estimated_wait_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    notification_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    store: Mapped[Store] = relationship(back_populates="tickets")
    events: Mapped[list[QueueEvent]] = relationship(
        back_populates="queue_ticket",
        cascade="all, delete-orphan",
        order_by="QueueEvent.created_at",
    )
    table_assignments: Mapped[list[TableAssignment]] = relationship(
        back_populates="queue_ticket",
        cascade="all, delete-orphan",
    )
    push_links: Mapped[list[TicketPushSubscription]] = relationship(
        back_populates="queue_ticket",
        cascade="all, delete-orphan",
    )
    notifications: Mapped[list[Notification]] = relationship(
        back_populates="queue_ticket",
        cascade="all, delete-orphan",
    )


class QueueEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "queue_events"
    __table_args__ = (Index("ix_queue_events_ticket_created", "queue_ticket_id", "created_at"),)

    queue_ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("queue_tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[QueueEventType] = mapped_column(
        SAEnum(QueueEventType, native_enum=False, length=24),
        nullable=False,
    )
    previous_status: Mapped[QueueStatus | None] = mapped_column(
        SAEnum(QueueStatus, native_enum=False, length=16),
        nullable=True,
    )
    new_status: Mapped[QueueStatus] = mapped_column(
        SAEnum(QueueStatus, native_enum=False, length=16),
        nullable=False,
    )
    performed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        default=dict,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    queue_ticket: Mapped[QueueTicket] = relationship(back_populates="events")
