from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.core.permissions import BusinessRole, StoreRole
from app.models.enums import MembershipStatus
from app.schemas.common import ORMModel


class EmployeeCreate(BaseModel):
    business_id: uuid.UUID
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    phone_number: str | None = Field(default=None, max_length=32)
    password: str = Field(min_length=8, max_length=128)
    role: StoreRole
    store_ids: list[uuid.UUID] = Field(default_factory=list)


class EmployeeUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    phone_number: str | None = Field(default=None, max_length=32)
    role: StoreRole | None = None
    status: MembershipStatus | None = None
    store_ids: list[uuid.UUID] | None = None


class AssignStoreRequest(BaseModel):
    store_id: uuid.UUID
    role: StoreRole


class EmployeeStoreAssignmentResponse(BaseModel):
    store_id: uuid.UUID
    store_name: str
    role: StoreRole
    status: MembershipStatus
    assigned_at: datetime


class EmployeeResponse(ORMModel):
    id: uuid.UUID
    user_id: uuid.UUID
    business_id: uuid.UUID
    full_name: str
    email: str
    phone_number: str | None = None
    role: BusinessRole
    status: MembershipStatus
    is_active: bool
    joined_at: datetime
    stores: list[EmployeeStoreAssignmentResponse] = Field(default_factory=list)
