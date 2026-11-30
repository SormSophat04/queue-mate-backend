from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import BusinessRole
from app.db.dependencies import RequestContext, get_current_user, get_request_context
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import APIResponse, make_pagination_meta, ok
from app.schemas.employee import (
    AssignStoreRequest,
    EmployeeCreate,
    EmployeeResponse,
    EmployeeUpdate,
)
from app.services import employee_service

router = APIRouter(prefix="/employees", tags=["Employees"])


@router.get("", response_model=APIResponse[list[EmployeeResponse]])
async def list_employees(
    business_id: uuid.UUID | None = Query(default=None),
    store_id: uuid.UUID | None = Query(default=None),
    role: BusinessRole | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    items, total = await employee_service.list_employees(
        db,
        current_user,
        business_id=business_id,
        store_id=store_id,
        role=role,
        search=search,
        page=page,
        page_size=page_size,
    )
    return ok(
        [item.model_dump(mode="json") for item in items],
        message="Employees retrieved",
        meta=make_pagination_meta(page, page_size, total),
    )


@router.post("", response_model=APIResponse[EmployeeResponse], status_code=status.HTTP_201_CREATED)
async def create_employee(
    payload: EmployeeCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    emp = await employee_service.create_employee(db, current_user, payload, ctx)
    return ok(emp.model_dump(mode="json"), message="Employee created successfully")


@router.get("/{employee_id}", response_model=APIResponse[EmployeeResponse])
async def get_employee(
    employee_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    emp = await employee_service.get_employee(db, current_user, employee_id)
    return ok(emp.model_dump(mode="json"), message="Employee retrieved")


@router.patch("/{employee_id}", response_model=APIResponse[EmployeeResponse])
async def update_employee(
    employee_id: uuid.UUID,
    payload: EmployeeUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    emp = await employee_service.update_employee(db, current_user, employee_id, payload, ctx)
    return ok(emp.model_dump(mode="json"), message="Employee updated successfully")


@router.delete("/{employee_id}", response_model=APIResponse[dict])
async def delete_employee(
    employee_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await employee_service.delete_employee(db, current_user, employee_id, ctx)
    return ok({"removed": True}, message="Employee removed from business")


@router.post("/{employee_id}/assign-store", response_model=APIResponse[EmployeeResponse])
async def assign_store(
    employee_id: uuid.UUID,
    payload: AssignStoreRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    emp = await employee_service.assign_employee_to_store(
        db, current_user, employee_id, payload, ctx
    )
    return ok(emp.model_dump(mode="json"), message="Employee assigned to store successfully")
