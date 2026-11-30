from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import get_current_user, require_superuser
from app.db.session import get_db
from app.models.user import User
from app.schemas.analytics import (
    BusinessAnalyticsResponse,
    PeakHourPoint,
    PlatformAnalyticsResponse,
    StoreAnalyticsResponse,
    StoreQueueRealtimeAnalyticsResponse,
)
from app.schemas.common import APIResponse, ok
from app.services import analytics_service

router = APIRouter(prefix="/analytics", tags=["Analytics"])


@router.get("/platform", response_model=APIResponse[PlatformAnalyticsResponse])
async def platform_analytics(
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    _superuser: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
):
    data = await analytics_service.get_platform_analytics(
        db, start_date=start_date, end_date=end_date
    )
    return ok(data.model_dump(mode="json"), message="Platform analytics retrieved")


@router.get("/business", response_model=APIResponse[BusinessAnalyticsResponse])
async def business_analytics(
    business_id: uuid.UUID | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    data = await analytics_service.get_business_analytics(
        db,
        current_user,
        business_id=business_id,
        start_date=start_date,
        end_date=end_date,
    )
    return ok(data.model_dump(mode="json"), message="Business analytics retrieved")


@router.get("/stores/{store_id}", response_model=APIResponse[StoreAnalyticsResponse])
async def store_analytics(
    store_id: uuid.UUID,
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    data = await analytics_service.get_store_analytics(
        db, current_user, store_id, start_date=start_date, end_date=end_date
    )
    return ok(data.model_dump(mode="json"), message="Store analytics retrieved")


@router.get(
    "/stores/{store_id}/queue", response_model=APIResponse[StoreQueueRealtimeAnalyticsResponse]
)
async def store_queue_analytics(
    store_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    data = await analytics_service.get_store_queue_realtime_analytics(db, current_user, store_id)
    return ok(data.model_dump(mode="json"), message="Store real-time queue analytics retrieved")


@router.get("/stores/{store_id}/peak-hours", response_model=APIResponse[list[PeakHourPoint]])
async def store_peak_hours(
    store_id: uuid.UUID,
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    points = await analytics_service.get_store_peak_hours(
        db, current_user, store_id, start_date=start_date, end_date=end_date
    )
    return ok([p.model_dump(mode="json") for p in points], message="Store peak hours retrieved")
