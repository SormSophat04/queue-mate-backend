from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import RequestContext, get_current_user, get_request_context
from app.db.session import get_db
from app.models.enums import StoreStatus
from app.models.user import User
from app.schemas.common import APIResponse, make_pagination_meta, ok
from app.schemas.store import (
    StoreCreate,
    StoreResponse,
    StoreSettingsResponse,
    StoreSettingsUpdate,
    StoreStatusUpdate,
    StoreUpdate,
)
from app.services import store_service

router = APIRouter(prefix="/stores", tags=["Stores"])


@router.get("", response_model=APIResponse[list[StoreResponse]])
async def list_stores(
    business_id: uuid.UUID | None = Query(default=None),
    status_filter: StoreStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stores, total = await store_service.list_stores(
        db,
        current_user,
        business_id=business_id,
        status=status_filter,
        search=search,
        page=page,
        page_size=page_size,
    )
    items = [StoreResponse.model_validate(s).model_dump(mode="json") for s in stores]
    return ok(items, message="Stores retrieved", meta=make_pagination_meta(page, page_size, total))


@router.post("", response_model=APIResponse[StoreResponse], status_code=status.HTTP_201_CREATED)
async def create_store(
    payload: StoreCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    store = await store_service.create_store(db, current_user, payload, ctx)
    return ok(
        StoreResponse.model_validate(store).model_dump(mode="json"),
        message="Store created successfully",
    )


@router.get("/{store_id}", response_model=APIResponse[StoreResponse])
async def get_store(
    store_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    store = await store_service.get_store(db, current_user, store_id)
    return ok(
        StoreResponse.model_validate(store).model_dump(mode="json"), message="Store retrieved"
    )


@router.patch("/{store_id}", response_model=APIResponse[StoreResponse])
async def update_store(
    store_id: uuid.UUID,
    payload: StoreUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    store = await store_service.update_store(db, current_user, store_id, payload, ctx)
    return ok(
        StoreResponse.model_validate(store).model_dump(mode="json"),
        message="Store updated successfully",
    )


@router.patch("/{store_id}/status", response_model=APIResponse[StoreResponse])
async def update_store_status(
    store_id: uuid.UUID,
    payload: StoreStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    store = await store_service.update_store_status(db, current_user, store_id, payload, ctx)
    return ok(
        StoreResponse.model_validate(store).model_dump(mode="json"), message="Store status updated"
    )


@router.get("/{store_id}/settings", response_model=APIResponse[StoreSettingsResponse])
async def get_store_settings(
    store_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    settings_row = await store_service.get_store_settings(db, current_user, store_id)
    return ok(
        StoreSettingsResponse.model_validate(settings_row).model_dump(mode="json"),
        message="Store settings retrieved",
    )


@router.patch("/{store_id}/settings", response_model=APIResponse[StoreSettingsResponse])
async def update_store_settings(
    store_id: uuid.UUID,
    payload: StoreSettingsUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    settings_row = await store_service.update_store_settings(
        db, current_user, store_id, payload, ctx
    )
    return ok(
        StoreSettingsResponse.model_validate(settings_row).model_dump(mode="json"),
        message="Store settings updated",
    )
