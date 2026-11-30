from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import (
    RequestContext,
    get_current_user,
    get_request_context,
    require_superuser,
)
from app.db.session import get_db
from app.models.enums import BusinessStatus
from app.models.user import User
from app.schemas.business import (
    BusinessCreate,
    BusinessResponse,
    BusinessStatusUpdate,
    BusinessUpdate,
    PlatformSettingsResponse,
    PlatformSettingsUpdate,
)
from app.schemas.common import APIResponse, make_pagination_meta, ok
from app.services import business_service

router = APIRouter(tags=["Businesses"])


@router.get("/businesses", response_model=APIResponse[list[BusinessResponse]])
async def list_businesses(
    search: str | None = Query(default=None, max_length=120),
    status_filter: BusinessStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    items, total = await business_service.list_businesses(
        db,
        current_user,
        search=search,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    return ok(
        [item.model_dump(mode="json") for item in items],
        message="Businesses retrieved",
        meta=make_pagination_meta(page, page_size, total),
    )


@router.post(
    "/businesses", response_model=APIResponse[BusinessResponse], status_code=status.HTTP_201_CREATED
)
async def create_business(
    payload: BusinessCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    biz = await business_service.create_business(db, current_user, payload, ctx)
    return ok(biz.model_dump(mode="json"), message="Business created successfully")


@router.get("/businesses/{business_id}", response_model=APIResponse[BusinessResponse])
async def get_business(
    business_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    biz = await business_service.get_business(db, current_user, business_id)
    return ok(biz.model_dump(mode="json"), message="Business retrieved")


@router.patch("/businesses/{business_id}", response_model=APIResponse[BusinessResponse])
async def update_business(
    business_id: uuid.UUID,
    payload: BusinessUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    biz = await business_service.update_business(db, current_user, business_id, payload, ctx)
    return ok(biz.model_dump(mode="json"), message="Business updated successfully")


@router.patch("/businesses/{business_id}/status", response_model=APIResponse[BusinessResponse])
async def update_business_status(
    business_id: uuid.UUID,
    payload: BusinessStatusUpdate,
    superuser: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    biz = await business_service.update_business_status(db, superuser, business_id, payload, ctx)
    return ok(biz.model_dump(mode="json"), message="Business status updated")


@router.get("/platform/settings", response_model=APIResponse[PlatformSettingsResponse])
async def get_platform_settings(
    _superuser: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
):
    settings_row = await business_service.get_or_create_platform_settings(db)
    return ok(PlatformSettingsResponse.model_validate(settings_row).model_dump(mode="json"))


@router.patch("/platform/settings", response_model=APIResponse[PlatformSettingsResponse])
async def update_platform_settings(
    payload: PlatformSettingsUpdate,
    superuser: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    settings_row = await business_service.update_platform_settings(db, superuser, payload, ctx)
    return ok(
        PlatformSettingsResponse.model_validate(settings_row).model_dump(mode="json"),
        message="Platform settings updated",
    )
