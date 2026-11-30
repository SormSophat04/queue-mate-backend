from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.types import PortableUUID, UTCDateTime
from app.models.enums import TableAssignmentStatus, TableStatus

if TYPE_CHECKING:
    from app.models.queue import QueueTicket
    from app.models.store import Store


class RestaurantTable(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "restaurant_tables"
    __table_args__ = (
        UniqueConstraint("store_id", "table_number", name="uq_restaurant_tables_store_number"),
        CheckConstraint("capacity > 0", name="table_capacity_positive"),
        Index("ix_restaurant_tables_store_status", "store_id", "status"),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("stores.id", ondelete="CASCADE"),
        nullable=False,
    )
    table_number: Mapped[str] = mapped_column(String(40), nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    zone: Mapped[str] = mapped_column(
        String(80), nullable=False, default="Main Hall", server_default="Main Hall"
    )
    status: Mapped[TableStatus] = mapped_column(
        SAEnum(TableStatus, native_enum=False, length=24),
        nullable=False,
        default=TableStatus.AVAILABLE,
        server_default=TableStatus.AVAILABLE.value,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    store: Mapped[Store] = relationship(back_populates="tables")
    assignments: Mapped[list[TableAssignment]] = relationship(
        back_populates="table",
        cascade="all, delete-orphan",
    )


class TableAssignment(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "table_assignments"
    __table_args__ = (
        Index("ix_table_assignments_table_id", "table_id"),
        Index("ix_table_assignments_ticket_id", "queue_ticket_id"),
        Index(
            "uq_table_assignments_active_table",
            "table_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
            sqlite_where=text("status = 'ACTIVE'"),
        ),
        Index(
            "uq_table_assignments_active_ticket",
            "queue_ticket_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
            sqlite_where=text("status = 'ACTIVE'"),
        ),
    )

    table_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("restaurant_tables.id", ondelete="CASCADE"),
        nullable=False,
    )
    queue_ticket_id: Mapped[uuid.UUID] = mapped_column(
        PortableUUID,
        ForeignKey("queue_tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        PortableUUID,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        server_default=func.now(),
    )
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    status: Mapped[TableAssignmentStatus] = mapped_column(
        SAEnum(TableAssignmentStatus, native_enum=False, length=16),
        nullable=False,
        default=TableAssignmentStatus.ACTIVE,
        server_default=TableAssignmentStatus.ACTIVE.value,
    )

    table: Mapped[RestaurantTable] = relationship(back_populates="assignments")
    queue_ticket: Mapped[QueueTicket] = relationship(back_populates="table_assignments")
