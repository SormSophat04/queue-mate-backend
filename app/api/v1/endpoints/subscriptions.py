from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import Permission
from app.db.dependencies import (
    RequestContext,
    get_current_user,
    get_request_context,
    require_superuser,
    verify_business_access,
)
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import APIResponse, ok
from app.schemas.subscription import (
    BusinessSubscriptionResponse,
    BusinessSubscriptionUpdate,
    SubscriptionPlanCreate,
    SubscriptionPlanResponse,
    SubscriptionPlanUpdate,
)
from app.services import subscription_service

router = APIRouter(tags=["Subscriptions"])


@router.get("/subscription-plans", response_model=APIResponse[list[SubscriptionPlanResponse]])
async def list_subscription_plans(
    include_inactive: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
):
    plans = await subscription_service.list_plans(db, include_inactive=include_inactive)
    return ok([SubscriptionPlanResponse.model_validate(p).model_dump(mode="json") for p in plans])


@router.get(
    "/business-subscriptions", response_model=APIResponse[list[BusinessSubscriptionResponse]]
)
async def list_all_business_subscriptions(
    _superuser: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
):
    items = await subscription_service.list_all_business_subscriptions(db)
    return ok(
        [item.model_dump(mode="json") for item in items], message="Business subscriptions retrieved"
    )


@router.post(
    "/subscription-plans",
    response_model=APIResponse[SubscriptionPlanResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_subscription_plan(
    payload: SubscriptionPlanCreate,
    superuser: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    plan = await subscription_service.create_plan(db, payload, superuser.id, ctx)
    return ok(
        SubscriptionPlanResponse.model_validate(plan).model_dump(mode="json"),
        message="Subscription plan created",
    )


@router.patch("/subscription-plans/{plan_id}", response_model=APIResponse[SubscriptionPlanResponse])
async def update_subscription_plan(
    plan_id: uuid.UUID,
    payload: SubscriptionPlanUpdate,
    superuser: User = Depends(require_superuser),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    plan = await subscription_service.update_plan(db, plan_id, payload, superuser.id, ctx)
    return ok(
        SubscriptionPlanResponse.model_validate(plan).model_dump(mode="json"),
        message="Subscription plan updated",
    )


@router.get(
    "/businesses/{business_id}/subscription",
    response_model=APIResponse[BusinessSubscriptionResponse],
)
async def get_business_subscription(
    business_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_business_access(db, current_user, business_id, Permission.SUBSCRIPTION_READ)
    sub = await subscription_service.get_business_subscription_details(db, business_id)
    return ok(sub.model_dump(mode="json"), message="Business subscription retrieved")


@router.patch(
    "/businesses/{business_id}/subscription",
    response_model=APIResponse[BusinessSubscriptionResponse],
)
async def update_business_subscription(
    business_id: uuid.UUID,
    payload: BusinessSubscriptionUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await verify_business_access(db, current_user, business_id, Permission.BUSINESS_WRITE)
    sub = await subscription_service.update_business_subscription(
        db, business_id, payload, current_user.id, current_user.is_superuser, ctx
    )
    return ok(sub.model_dump(mode="json"), message="Business subscription updated")
