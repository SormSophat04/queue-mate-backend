from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import RequestContext, get_current_user, get_request_context
from app.db.session import get_db
from app.models.enums import TableStatus
from app.models.user import User
from app.schemas.common import APIResponse, ok
from app.schemas.table import TableAssignRequest, TableCreate, TableResponse, TableUpdate
from app.services import table_service

router = APIRouter(tags=["Tables"])


@router.get("/stores/{store_id}/tables", response_model=APIResponse[list[TableResponse]])
async def list_store_tables(
    store_id: uuid.UUID,
    status_filter: TableStatus | None = Query(default=None, alias="status"),
    available_only: bool = Query(default=False),
    min_capacity: int | None = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tables = await table_service.list_store_tables(
        db,
        current_user,
        store_id,
        status_filter=status_filter,
        available_only=available_only,
        min_capacity=min_capacity,
    )
    return ok([t.model_dump(mode="json") for t in tables], message="Store tables retrieved")


@router.post(
    "/stores/{store_id}/tables",
    response_model=APIResponse[TableResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_store_table(
    store_id: uuid.UUID,
    payload: TableCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    table = await table_service.create_table(db, current_user, store_id, payload, ctx)
    return ok(table.model_dump(mode="json"), message="Table created successfully")


@router.get("/tables/{table_id}", response_model=APIResponse[TableResponse])
async def get_table(
    table_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    table = await table_service.get_table(db, current_user, table_id)
    return ok(table.model_dump(mode="json"), message="Table retrieved")


@router.patch("/tables/{table_id}", response_model=APIResponse[TableResponse])
async def update_table(
    table_id: uuid.UUID,
    payload: TableUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    table = await table_service.update_table(db, current_user, table_id, payload, ctx)
    return ok(table.model_dump(mode="json"), message="Table updated successfully")


@router.delete("/tables/{table_id}", response_model=APIResponse[dict])
async def delete_table(
    table_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await table_service.delete_table(db, current_user, table_id, ctx)
    return ok({"deleted": True}, message="Table deleted successfully")


@router.post("/tables/{table_id}/assign", response_model=APIResponse[TableResponse])
async def assign_table(
    table_id: uuid.UUID,
    payload: TableAssignRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    table = await table_service.assign_table(db, current_user, table_id, payload, ctx)
    return ok(table.model_dump(mode="json"), message="Table assigned successfully")


@router.post("/tables/{table_id}/release", response_model=APIResponse[TableResponse])
async def release_table(
    table_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    table = await table_service.release_table(db, current_user, table_id, ctx)
    return ok(table.model_dump(mode="json"), message="Table released and marked available")
