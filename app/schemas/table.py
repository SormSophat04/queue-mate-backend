from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import TableAssignmentStatus, TableStatus
from app.schemas.common import ORMModel


class TableCreate(BaseModel):
    table_number: str = Field(min_length=1, max_length=40)
    capacity: int = Field(ge=1, le=50)
    zone: str = Field(default="Main Hall", min_length=1, max_length=80)
    status: TableStatus = TableStatus.AVAILABLE
    description: str | None = Field(default=None, max_length=500)


class TableUpdate(BaseModel):
    table_number: str | None = Field(default=None, min_length=1, max_length=40)
    capacity: int | None = Field(default=None, ge=1, le=50)
    zone: str | None = Field(default=None, min_length=1, max_length=80)
    status: TableStatus | None = None
    description: str | None = Field(default=None, max_length=500)


class TableAssignRequest(BaseModel):
    queue_ticket_id: uuid.UUID
    mode: Literal["SEAT", "RESERVE"] = "SEAT"


class ActiveAssignmentSummary(BaseModel):
    assignment_id: uuid.UUID
    queue_ticket_id: uuid.UUID
    queue_number: str
    customer_name: str | None = None
    party_size: int
    assigned_at: datetime


class TableResponse(ORMModel):
    id: uuid.UUID
    store_id: uuid.UUID
    table_number: str
    capacity: int
    zone: str
    status: TableStatus
    description: str | None = None
    current_ticket_id: uuid.UUID | None = None
    active_assignment: ActiveAssignmentSummary | None = None
    created_at: datetime
    updated_at: datetime


class TableAssignmentResponse(ORMModel):
    id: uuid.UUID
    table_id: uuid.UUID
    queue_ticket_id: uuid.UUID
    assigned_by: uuid.UUID | None = None
    assigned_at: datetime
    released_at: datetime | None = None
    status: TableAssignmentStatus
