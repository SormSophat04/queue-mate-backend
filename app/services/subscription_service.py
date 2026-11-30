from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PlanLimitExceededError,
)
from app.db.dependencies import RequestContext
from app.models.business import BusinessMember
from app.models.enums import (
    BillingInterval,
    MembershipStatus,
    SubscriptionStatus,
)
from app.models.queue import QueueTicket
from app.models.store import Store
from app.models.subscription import BusinessSubscription, SubscriptionPlan
from app.schemas.subscription import (
    BusinessSubscriptionResponse,
    BusinessSubscriptionUpdate,
    BusinessSubscriptionUsage,
    SubscriptionPlanCreate,
    SubscriptionPlanResponse,
    SubscriptionPlanUpdate,
)
from app.services.audit_service import record_audit_log
from app.utils.time import utc_now


async def list_plans(db: AsyncSession, include_inactive: bool = False) -> list[SubscriptionPlan]:
    stmt = select(SubscriptionPlan).order_by(SubscriptionPlan.price.asc())
    if not include_inactive:
        stmt = stmt.where(SubscriptionPlan.is_active.is_(True))
    return list(await db.scalars(stmt))


async def list_all_business_subscriptions(
    db: AsyncSession,
) -> list[BusinessSubscriptionResponse]:
    subs = list(
        await db.scalars(
            select(BusinessSubscription)
            .options(selectinload(BusinessSubscription.plan))
            .order_by(BusinessSubscription.created_at.desc())
        )
    )
    seen: set[uuid.UUID] = set()
    latest_per_business: list[BusinessSubscription] = []
    for sub in subs:
        if sub.business_id not in seen:
            seen.add(sub.business_id)
            latest_per_business.append(sub)
    results: list[BusinessSubscriptionResponse] = []
    for sub in latest_per_business:
        results.append(await get_business_subscription_details(db, sub.business_id))
    return results


async def create_plan(
    db: AsyncSession,
    payload: SubscriptionPlanCreate,
    actor_user_id: uuid.UUID,
    ctx: RequestContext,
) -> SubscriptionPlan:
    dup = await db.scalar(
        select(SubscriptionPlan.id).where(
            (SubscriptionPlan.tier == payload.tier)
            | (SubscriptionPlan.name == payload.name.strip())
        )
    )
    if dup is not None:
        raise ConflictError("A subscription plan with this tier or name already exists.")

    plan = SubscriptionPlan(
        tier=payload.tier,
        name=payload.name.strip(),
        description=payload.description,
        price=payload.price,
        yearly_price=payload.yearly_price,
        billing_interval=payload.billing_interval,
        maximum_stores=payload.maximum_stores,
        maximum_employees=payload.maximum_employees,
        maximum_monthly_tickets=payload.maximum_monthly_tickets,
        features=payload.features,
        is_active=payload.is_active,
        is_popular=payload.is_popular,
    )
    db.add(plan)
    await db.flush()
    await record_audit_log(
        db,
        action="SUBSCRIPTION_PLAN_CREATED",
        resource_type="SubscriptionPlan",
        resource_id=plan.id,
        user_id=actor_user_id,
        metadata={"tier": plan.tier.value, "name": plan.name},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(plan)
    return plan


async def update_plan(
    db: AsyncSession,
    plan_id: uuid.UUID,
    payload: SubscriptionPlanUpdate,
    actor_user_id: uuid.UUID,
    ctx: RequestContext,
) -> SubscriptionPlan:
    plan = await db.get(SubscriptionPlan, plan_id)
    if plan is None:
        raise NotFoundError("Subscription plan not found", code="PLAN_NOT_FOUND")

    update_data = payload.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(plan, field, value)

    await record_audit_log(
        db,
        action="SUBSCRIPTION_PLAN_UPDATED",
        resource_type="SubscriptionPlan",
        resource_id=plan.id,
        user_id=actor_user_id,
        metadata={"updated_fields": sorted(update_data.keys())},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(plan)
    return plan


async def get_active_business_subscription(
    db: AsyncSession,
    business_id: uuid.UUID,
) -> BusinessSubscription | None:
    stmt = (
        select(BusinessSubscription)
        .options(selectinload(BusinessSubscription.plan))
        .where(BusinessSubscription.business_id == business_id)
        .order_by(BusinessSubscription.created_at.desc())
        .limit(1)
    )
    return await db.scalar(stmt)


async def _require_active_subscription(
    db: AsyncSession,
    business_id: uuid.UUID,
) -> BusinessSubscription:
    sub = await get_active_business_subscription(db, business_id)
    if sub is None:
        raise PlanLimitExceededError(
            "This business does not have an active subscription plan.",
            details={"business_id": str(business_id)},
        )
    now = utc_now()
    if sub.status not in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING):
        raise PlanLimitExceededError(
            f"Business subscription is {sub.status.value} and cannot perform this action.",
            details={"status": sub.status.value},
        )
    if sub.expires_at is not None and sub.expires_at <= now:
        raise PlanLimitExceededError(
            "Business subscription has expired. Please renew or upgrade your plan.",
            details={"expired_at": sub.expires_at.isoformat()},
        )
    return sub


async def enforce_store_limit(db: AsyncSession, business_id: uuid.UUID) -> None:
    sub = await _require_active_subscription(db, business_id)
    current_stores = (
        await db.scalar(select(func.count(Store.id)).where(Store.business_id == business_id)) or 0
    )
    if current_stores >= sub.plan.maximum_stores:
        raise PlanLimitExceededError(
            f"Store limit reached for {sub.plan.name} plan ({sub.plan.maximum_stores} stores maximum).",
            details={
                "resource": "stores",
                "current": current_stores,
                "limit": sub.plan.maximum_stores,
                "plan_tier": sub.plan.tier.value,
            },
        )


async def enforce_employee_limit(db: AsyncSession, business_id: uuid.UUID) -> None:
    sub = await _require_active_subscription(db, business_id)
    current_employees = (
        await db.scalar(
            select(func.count(BusinessMember.id)).where(
                BusinessMember.business_id == business_id,
                BusinessMember.status == MembershipStatus.ACTIVE,
            )
        )
        or 0
    )
    if current_employees >= sub.plan.maximum_employees:
        raise PlanLimitExceededError(
            f"Employee limit reached for {sub.plan.name} plan ({sub.plan.maximum_employees} active members maximum).",
            details={
                "resource": "employees",
                "current": current_employees,
                "limit": sub.plan.maximum_employees,
                "plan_tier": sub.plan.tier.value,
            },
        )


async def enforce_monthly_ticket_limit(db: AsyncSession, business_id: uuid.UUID) -> None:
    sub = await get_active_business_subscription(db, business_id)
    if sub is None:
        return
    if sub.status not in (SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING):
        raise PlanLimitExceededError("Business subscription is not active.")
    now = utc_now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    monthly_tickets = (
        await db.scalar(
            select(func.count(QueueTicket.id))
            .join(Store, Store.id == QueueTicket.store_id)
            .where(
                Store.business_id == business_id,
                QueueTicket.created_at >= month_start,
            )
        )
        or 0
    )
    if monthly_tickets >= sub.plan.maximum_monthly_tickets:
        raise PlanLimitExceededError(
            f"Monthly queue ticket limit reached for {sub.plan.name} plan.",
            details={
                "resource": "monthly_tickets",
                "current": monthly_tickets,
                "limit": sub.plan.maximum_monthly_tickets,
                "plan_tier": sub.plan.tier.value,
            },
        )


async def get_business_subscription_details(
    db: AsyncSession,
    business_id: uuid.UUID,
) -> BusinessSubscriptionResponse:
    sub = await get_active_business_subscription(db, business_id)
    if sub is None:
        raise NotFoundError(
            "No subscription found for this business", code="SUBSCRIPTION_NOT_FOUND"
        )

    now = utc_now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    stores_used = (
        await db.scalar(select(func.count(Store.id)).where(Store.business_id == business_id)) or 0
    )
    employees_used = (
        await db.scalar(
            select(func.count(BusinessMember.id)).where(
                BusinessMember.business_id == business_id,
                BusinessMember.status == MembershipStatus.ACTIVE,
            )
        )
        or 0
    )
    monthly_tickets_used = (
        await db.scalar(
            select(func.count(QueueTicket.id))
            .join(Store, Store.id == QueueTicket.store_id)
            .where(Store.business_id == business_id, QueueTicket.created_at >= month_start)
        )
        or 0
    )

    return BusinessSubscriptionResponse(
        id=sub.id,
        business_id=sub.business_id,
        subscription_plan_id=sub.subscription_plan_id,
        status=sub.status,
        billing_interval=sub.billing_interval,
        starts_at=sub.starts_at,
        expires_at=sub.expires_at,
        created_at=sub.created_at,
        updated_at=sub.updated_at,
        plan=SubscriptionPlanResponse.model_validate(sub.plan),
        usage=BusinessSubscriptionUsage(
            stores_used=stores_used,
            maximum_stores=sub.plan.maximum_stores,
            employees_used=employees_used,
            maximum_employees=sub.plan.maximum_employees,
            monthly_tickets_used=monthly_tickets_used,
            maximum_monthly_tickets=sub.plan.maximum_monthly_tickets,
        ),
    )


async def update_business_subscription(
    db: AsyncSession,
    business_id: uuid.UUID,
    payload: BusinessSubscriptionUpdate,
    actor_user_id: uuid.UUID,
    is_superuser: bool,
    ctx: RequestContext,
) -> BusinessSubscriptionResponse:
    sub = await get_active_business_subscription(db, business_id)
    if sub is None:
        raise NotFoundError("Business subscription not found", code="SUBSCRIPTION_NOT_FOUND")

    target_plan: SubscriptionPlan | None = None
    if payload.subscription_plan_id is not None:
        target_plan = await db.get(SubscriptionPlan, payload.subscription_plan_id)
    elif payload.tier is not None:
        target_plan = await db.scalar(
            select(SubscriptionPlan).where(SubscriptionPlan.tier == payload.tier)
        )

    if (payload.subscription_plan_id or payload.tier) and target_plan is None:
        raise NotFoundError("Target subscription plan not found", code="PLAN_NOT_FOUND")

    if target_plan is not None:
        if not target_plan.is_active and not is_superuser:
            raise BadRequestError("Selected subscription plan is no longer active")
        sub.subscription_plan_id = target_plan.id
        sub.status = SubscriptionStatus.ACTIVE
        now = utc_now()
        interval = payload.billing_interval or sub.billing_interval
        sub.billing_interval = interval
        sub.starts_at = now
        sub.expires_at = now + timedelta(days=365 if interval == BillingInterval.YEARLY else 30)
    elif payload.billing_interval is not None:
        sub.billing_interval = payload.billing_interval

    if payload.status is not None and is_superuser:
        sub.status = payload.status

    await record_audit_log(
        db,
        action="BUSINESS_SUBSCRIPTION_UPDATED",
        resource_type="BusinessSubscription",
        resource_id=sub.id,
        user_id=actor_user_id,
        business_id=business_id,
        metadata={
            "plan_id": str(sub.subscription_plan_id),
            "status": sub.status.value,
            "billing_interval": sub.billing_interval.value,
        },
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    return await get_business_subscription_details(db, business_id)
