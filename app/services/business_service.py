from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError
from app.core.permissions import BusinessRole, Permission
from app.db.dependencies import (
    RequestContext,
    get_accessible_business_ids,
    verify_business_access,
)
from app.models.audit import PlatformSettings
from app.models.business import Business, BusinessMember
from app.models.enums import (
    BillingInterval,
    BusinessStatus,
    MembershipStatus,
    SubscriptionStatus,
    SubscriptionTier,
)
from app.models.store import Store
from app.models.subscription import BusinessSubscription, SubscriptionPlan
from app.models.user import User
from app.schemas.business import (
    BusinessCreate,
    BusinessResponse,
    BusinessStatusUpdate,
    BusinessUpdate,
    PlatformSettingsUpdate,
)
from app.services.audit_service import record_audit_log
from app.utils.time import slugify, utc_now


async def _enrich_businesses(
    db: AsyncSession, businesses: list[Business]
) -> list[BusinessResponse]:
    if not businesses:
        return []
    biz_ids = [b.id for b in businesses]

    store_counts_rows = (
        await db.execute(
            select(Store.business_id, func.count(Store.id))
            .where(Store.business_id.in_(biz_ids))
            .group_by(Store.business_id)
        )
    ).all()
    store_counts = {biz_id: int(cnt) for biz_id, cnt in store_counts_rows}

    sub_rows = (
        await db.execute(
            select(BusinessSubscription.business_id, SubscriptionPlan.tier)
            .join(
                SubscriptionPlan, SubscriptionPlan.id == BusinessSubscription.subscription_plan_id
            )
            .where(BusinessSubscription.business_id.in_(biz_ids))
            .order_by(BusinessSubscription.created_at.desc())
        )
    ).all()
    tiers: dict[uuid.UUID, SubscriptionTier] = {}
    for biz_id, tier in sub_rows:
        if biz_id not in tiers:
            tiers[biz_id] = tier

    responses: list[BusinessResponse] = []
    for biz in businesses:
        item = BusinessResponse.model_validate(biz)
        item.store_count = store_counts.get(biz.id, 0)
        item.subscription_tier = tiers.get(biz.id)
        responses.append(item)
    return responses


async def list_businesses(
    db: AsyncSession,
    user: User,
    *,
    search: str | None = None,
    status: BusinessStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[BusinessResponse], int]:
    accessible_ids = await get_accessible_business_ids(db, user)
    if accessible_ids is not None and not accessible_ids:
        return [], 0

    stmt = select(Business)
    count_stmt = select(func.count(Business.id))

    if accessible_ids is not None:
        stmt = stmt.where(Business.id.in_(accessible_ids))
        count_stmt = count_stmt.where(Business.id.in_(accessible_ids))

    if status is not None:
        stmt = stmt.where(Business.status == status)
        count_stmt = count_stmt.where(Business.status == status)

    if search:
        pattern = f"%{search.strip()}%"
        cond = (
            Business.name.ilike(pattern)
            | Business.email.ilike(pattern)
            | Business.slug.ilike(pattern)
        )
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = await db.scalar(count_stmt) or 0
    rows = list(
        await db.scalars(
            stmt.order_by(Business.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return await _enrich_businesses(db, rows), int(total)


async def create_business(
    db: AsyncSession,
    user: User,
    payload: BusinessCreate,
    ctx: RequestContext,
) -> BusinessResponse:
    slug = slugify(payload.slug or payload.name)
    exists = await db.scalar(select(Business.id).where(Business.slug == slug))
    if exists is not None:
        raise ConflictError(f"Business slug '{slug}' is already taken.", code="SLUG_CONFLICT")

    initials = (
        payload.logo_text or "".join(p[0].upper() for p in payload.name.split()[:2] if p) or "QM"
    )
    business = Business(
        name=payload.name.strip(),
        slug=slug,
        logo_url=payload.logo_url,
        logo_text=initials[:4],
        brand_color=payload.brand_color,
        email=payload.email.strip().lower(),
        phone_number=payload.phone_number.strip() if payload.phone_number else None,
        address=payload.address,
        industry=payload.industry.strip(),
        language=payload.language,
        description=payload.description,
        status=BusinessStatus.ACTIVE,
    )
    db.add(business)
    await db.flush()

    if not user.is_superuser:
        db.add(
            BusinessMember(
                business_id=business.id,
                user_id=user.id,
                role=BusinessRole.BUSINESS_OWNER,
                status=MembershipStatus.ACTIVE,
            )
        )

    plan = await db.scalar(
        select(SubscriptionPlan).where(SubscriptionPlan.tier == payload.subscription_tier)
    )
    if plan is None:
        plan = await db.scalar(
            select(SubscriptionPlan).where(SubscriptionPlan.tier == SubscriptionTier.FREE)
        )
    if plan is None:
        plan = SubscriptionPlan(
            tier=SubscriptionTier.FREE,
            name="Free",
            description="Starter plan for single-location venues.",
            price=Decimal("0.00"),
            yearly_price=Decimal("0.00"),
            billing_interval=BillingInterval.MONTHLY,
            maximum_stores=1,
            maximum_employees=3,
            maximum_monthly_tickets=500,
            features=["1 store location", "Permanent store QR code", "Up to 500 tickets / month"],
            is_active=True,
        )
        db.add(plan)
        await db.flush()

    now = utc_now()
    db.add(
        BusinessSubscription(
            business_id=business.id,
            subscription_plan_id=plan.id,
            status=SubscriptionStatus.ACTIVE,
            billing_interval=BillingInterval.MONTHLY,
            starts_at=now,
            expires_at=now + timedelta(days=30),
        )
    )

    await record_audit_log(
        db,
        action="BUSINESS_CREATED",
        resource_type="Business",
        resource_id=business.id,
        user_id=user.id,
        business_id=business.id,
        metadata={"name": business.name, "tier": plan.tier.value},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(business)
    enriched = await _enrich_businesses(db, [business])
    return enriched[0]


async def get_business(db: AsyncSession, user: User, business_id: uuid.UUID) -> BusinessResponse:
    access = await verify_business_access(db, user, business_id, Permission.BUSINESS_READ)
    enriched = await _enrich_businesses(db, [access.business])
    return enriched[0]


async def update_business(
    db: AsyncSession,
    user: User,
    business_id: uuid.UUID,
    payload: BusinessUpdate,
    ctx: RequestContext,
) -> BusinessResponse:
    access = await verify_business_access(db, user, business_id, Permission.BUSINESS_WRITE)
    biz = access.business
    update_data = payload.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        if field == "email" and isinstance(value, str):
            value = value.strip().lower()
        setattr(biz, field, value)

    await record_audit_log(
        db,
        action="BUSINESS_UPDATED",
        resource_type="Business",
        resource_id=biz.id,
        user_id=user.id,
        business_id=biz.id,
        metadata={"updated_fields": sorted(update_data.keys())},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(biz)
    enriched = await _enrich_businesses(db, [biz])
    return enriched[0]


async def update_business_status(
    db: AsyncSession,
    superuser: User,
    business_id: uuid.UUID,
    payload: BusinessStatusUpdate,
    ctx: RequestContext,
) -> BusinessResponse:
    access = await verify_business_access(db, superuser, business_id, Permission.PLATFORM_MANAGE)
    biz = access.business
    previous = biz.status
    biz.status = payload.status

    await record_audit_log(
        db,
        action="BUSINESS_STATUS_UPDATED",
        resource_type="Business",
        resource_id=biz.id,
        user_id=superuser.id,
        business_id=biz.id,
        metadata={"previous_status": previous.value, "new_status": payload.status.value},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(biz)
    enriched = await _enrich_businesses(db, [biz])
    return enriched[0]


async def get_or_create_platform_settings(db: AsyncSession) -> PlatformSettings:
    row = await db.scalar(select(PlatformSettings).limit(1))
    if row is None:
        row = PlatformSettings()
        db.add(row)
        await db.commit()
        await db.refresh(row)
    return row


async def update_platform_settings(
    db: AsyncSession,
    superuser: User,
    payload: PlatformSettingsUpdate,
    ctx: RequestContext,
) -> PlatformSettings:
    row = await get_or_create_platform_settings(db)
    update_data = payload.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(row, field, value)
    await record_audit_log(
        db,
        action="PLATFORM_SETTINGS_UPDATED",
        resource_type="PlatformSettings",
        resource_id=row.id,
        user_id=superuser.id,
        metadata={"updated_fields": sorted(update_data.keys())},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(row)
    return row
