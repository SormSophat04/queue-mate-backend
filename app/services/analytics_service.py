from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import Integer, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError
from app.core.permissions import Permission
from app.db.dependencies import (
    get_accessible_business_ids,
    verify_business_access,
    verify_store_access,
)
from app.models.business import Business
from app.models.enums import BusinessStatus, QueueStatus, SubscriptionStatus, TableStatus
from app.models.queue import QueueTicket
from app.models.store import Store
from app.models.subscription import BusinessSubscription, SubscriptionPlan
from app.models.table import RestaurantTable
from app.models.user import User
from app.schemas.analytics import (
    BusinessAnalyticsResponse,
    BusinessGrowthPoint,
    PeakHourPoint,
    PlatformAnalyticsResponse,
    StoreAnalyticsResponse,
    StoreComparisonItem,
    StoreQueueRealtimeAnalyticsResponse,
    TimeSeriesPoint,
)
from app.utils.time import get_store_local_date, utc_now


def _date_bounds(
    start_date: date | None, end_date: date | None
) -> tuple[datetime | None, datetime | None]:
    start_dt = datetime.combine(start_date, time.min, tzinfo=UTC) if start_date else None
    end_dt = datetime.combine(end_date, time.max, tzinfo=UTC) if end_date else None
    return start_dt, end_dt


def _is_sqlite(db: AsyncSession) -> bool:
    return db.get_bind().dialect.name == "sqlite"


def _bucket_label(bucket_value: Any, fmt: str) -> str:
    if isinstance(bucket_value, str):
        return bucket_value
    return str(bucket_value.strftime(fmt))


def _wait_minutes_expr(is_sqlite: bool):
    duration = (
        (func.julianday(QueueTicket.seated_at) - func.julianday(QueueTicket.joined_at)) * 1440.0
        if is_sqlite
        else func.extract("epoch", QueueTicket.seated_at - QueueTicket.joined_at) / 60.0
    )
    return case(
        (QueueTicket.seated_at.is_not(None), duration),
        else_=None,
    )


async def _aggregate_time_series(
    db: AsyncSession,
    *,
    trunc_unit: str,
    store_ids: list[uuid.UUID] | None = None,
    start_dt: datetime | None = None,
    end_dt: datetime | None = None,
) -> list[TimeSeriesPoint]:
    is_sqlite = _is_sqlite(db)
    fmt = "%Y-%m-%d" if trunc_unit == "day" else "%Y-%m"
    bucket = (
        func.strftime(fmt, QueueTicket.joined_at).label("bucket")
        if is_sqlite
        else func.date_trunc(trunc_unit, QueueTicket.joined_at).label("bucket")
    )
    stmt = select(
        bucket,
        func.count(QueueTicket.id).label("tickets"),
        func.count(case((QueueTicket.status == QueueStatus.SEATED, 1))).label("seated"),
        func.count(case((QueueTicket.status == QueueStatus.CANCELLED, 1))).label("cancelled"),
        func.coalesce(func.avg(_wait_minutes_expr(is_sqlite)), 0.0).label("avg_wait"),
    )
    if store_ids is not None:
        if not store_ids:
            return []
        stmt = stmt.where(QueueTicket.store_id.in_(store_ids))
    if start_dt is not None:
        stmt = stmt.where(QueueTicket.joined_at >= start_dt)
    if end_dt is not None:
        stmt = stmt.where(QueueTicket.joined_at <= end_dt)

    stmt = stmt.group_by(bucket).order_by(bucket.asc())
    rows = (await db.execute(stmt)).all()
    return [
        TimeSeriesPoint(
            label=_bucket_label(row.bucket, fmt),
            tickets=int(row.tickets),
            seated=int(row.seated),
            cancelled=int(row.cancelled),
            average_wait_minutes=round(float(row.avg_wait or 0.0), 2),
        )
        for row in rows
    ]


async def get_platform_analytics(
    db: AsyncSession,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> PlatformAnalyticsResponse:
    is_sqlite = _is_sqlite(db)
    start_dt, end_dt = _date_bounds(start_date, end_date)

    total_businesses = await db.scalar(select(func.count(Business.id))) or 0
    active_businesses = (
        await db.scalar(
            select(func.count(Business.id)).where(Business.status == BusinessStatus.ACTIVE)
        )
        or 0
    )
    total_stores = await db.scalar(select(func.count(Store.id))) or 0

    ticket_stmt = select(
        func.count(QueueTicket.id).label("total"),
        func.count(case((QueueTicket.status == QueueStatus.SEATED, 1))).label("served"),
        func.coalesce(func.avg(_wait_minutes_expr(is_sqlite)), 0.0).label("avg_wait"),
    )
    if start_dt is not None:
        ticket_stmt = ticket_stmt.where(QueueTicket.joined_at >= start_dt)
    if end_dt is not None:
        ticket_stmt = ticket_stmt.where(QueueTicket.joined_at <= end_dt)
    ticket_row = (await db.execute(ticket_stmt)).one()

    active_subs = (
        await db.scalar(
            select(func.count(BusinessSubscription.id)).where(
                BusinessSubscription.status.in_(
                    [SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING]
                )
            )
        )
        or 0
    )

    tier_rows = (
        await db.execute(
            select(SubscriptionPlan.tier, func.count(BusinessSubscription.id))
            .join(
                SubscriptionPlan, SubscriptionPlan.id == BusinessSubscription.subscription_plan_id
            )
            .where(
                BusinessSubscription.status.in_(
                    [SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING]
                )
            )
            .group_by(SubscriptionPlan.tier)
        )
    ).all()
    subs_by_tier = {tier.value: int(cnt) for tier, cnt in tier_rows}

    growth_bucket = (
        func.strftime("%Y-%m", Business.created_at).label("month_bucket")
        if is_sqlite
        else func.date_trunc("month", Business.created_at).label("month_bucket")
    )
    growth_stmt = select(growth_bucket, func.count(Business.id).label("cnt"))
    if start_dt is not None:
        growth_stmt = growth_stmt.where(Business.created_at >= start_dt)
    if end_dt is not None:
        growth_stmt = growth_stmt.where(Business.created_at <= end_dt)
    growth_rows = (
        await db.execute(growth_stmt.group_by(growth_bucket).order_by(growth_bucket.asc()))
    ).all()
    growth = [
        BusinessGrowthPoint(
            month=_bucket_label(row.month_bucket, "%Y-%m"), new_businesses=int(row.cnt)
        )
        for row in growth_rows
    ]

    daily_volume = await _aggregate_time_series(
        db, trunc_unit="day", start_dt=start_dt, end_dt=end_dt
    )

    return PlatformAnalyticsResponse(
        total_businesses=int(total_businesses),
        active_businesses=int(active_businesses),
        total_stores=int(total_stores),
        total_queue_tickets=int(ticket_row.total),
        total_customers_served=int(ticket_row.served),
        active_subscriptions=int(active_subs),
        average_wait_minutes=round(float(ticket_row.avg_wait or 0.0), 2),
        subscriptions_by_tier=subs_by_tier,
        business_growth=growth,
        daily_volume=daily_volume,
    )


async def get_business_analytics(
    db: AsyncSession,
    user: User,
    *,
    business_id: uuid.UUID | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> BusinessAnalyticsResponse:
    if business_id is None:
        accessible = await get_accessible_business_ids(db, user)
        if accessible is None:
            first_biz = await db.scalar(
                select(Business.id).order_by(Business.created_at.asc()).limit(1)
            )
            if first_biz is None:
                raise BadRequestError("No businesses exist on the platform yet.")
            business_id = first_biz
        elif accessible:
            business_id = accessible[0]
        else:
            raise BadRequestError("No accessible business found for your account.")

    await verify_business_access(db, user, business_id, Permission.ANALYTICS_BUSINESS)
    start_dt, end_dt = _date_bounds(start_date, end_date)

    stores = list(
        await db.scalars(
            select(Store).where(Store.business_id == business_id).order_by(Store.name.asc())
        )
    )
    store_ids = [s.id for s in stores]

    if not store_ids:
        return BusinessAnalyticsResponse(
            business_id=business_id,
            total_stores=0,
            total_tickets=0,
            customers_served=0,
            cancelled_tickets=0,
            average_waiting_time_minutes=0.0,
            average_party_size=0.0,
            queue_completion_rate=0.0,
            cancellation_rate=0.0,
            store_comparisons=[],
            daily_trend=[],
        )

    is_sqlite = _is_sqlite(db)
    agg_stmt = select(
        func.count(QueueTicket.id).label("total"),
        func.count(case((QueueTicket.status == QueueStatus.SEATED, 1))).label("served"),
        func.count(case((QueueTicket.status == QueueStatus.CANCELLED, 1))).label("cancelled"),
        func.coalesce(func.avg(_wait_minutes_expr(is_sqlite)), 0.0).label("avg_wait"),
        func.coalesce(func.avg(QueueTicket.party_size), 0.0).label("avg_party"),
    ).where(QueueTicket.store_id.in_(store_ids))

    if start_dt is not None:
        agg_stmt = agg_stmt.where(QueueTicket.joined_at >= start_dt)
    if end_dt is not None:
        agg_stmt = agg_stmt.where(QueueTicket.joined_at <= end_dt)
    agg = (await db.execute(agg_stmt)).one()

    total_tickets = int(agg.total)
    served = int(agg.served)
    cancelled = int(agg.cancelled)

    comp_stmt = (
        select(
            QueueTicket.store_id,
            func.count(QueueTicket.id).label("total"),
            func.count(case((QueueTicket.status == QueueStatus.SEATED, 1))).label("served"),
            func.count(case((QueueTicket.status == QueueStatus.CANCELLED, 1))).label("cancelled"),
            func.coalesce(func.avg(_wait_minutes_expr(is_sqlite)), 0.0).label("avg_wait"),
        )
        .where(QueueTicket.store_id.in_(store_ids))
        .group_by(QueueTicket.store_id)
    )
    if start_dt is not None:
        comp_stmt = comp_stmt.where(QueueTicket.joined_at >= start_dt)
    if end_dt is not None:
        comp_stmt = comp_stmt.where(QueueTicket.joined_at <= end_dt)
    comp_map = {row.store_id: row for row in (await db.execute(comp_stmt)).all()}

    comparisons: list[StoreComparisonItem] = []
    for st in stores:
        row = comp_map.get(st.id)
        st_total = int(row.total) if row else 0
        st_served = int(row.served) if row else 0
        st_cancelled = int(row.cancelled) if row else 0
        comparisons.append(
            StoreComparisonItem(
                store_id=st.id,
                store_name=st.name,
                store_code=st.store_code,
                total_tickets=st_total,
                customers_served=st_served,
                average_wait_minutes=round(float(row.avg_wait or 0.0), 2) if row else 0.0,
                completion_rate=round((st_served / st_total) * 100.0, 2) if st_total > 0 else 0.0,
                cancellation_rate=round((st_cancelled / st_total) * 100.0, 2)
                if st_total > 0
                else 0.0,
            )
        )

    daily_trend = await _aggregate_time_series(
        db, trunc_unit="day", store_ids=store_ids, start_dt=start_dt, end_dt=end_dt
    )

    return BusinessAnalyticsResponse(
        business_id=business_id,
        total_stores=len(stores),
        total_tickets=total_tickets,
        customers_served=served,
        cancelled_tickets=cancelled,
        average_waiting_time_minutes=round(float(agg.avg_wait or 0.0), 2),
        average_party_size=round(float(agg.avg_party or 0.0), 2),
        queue_completion_rate=round((served / total_tickets) * 100.0, 2)
        if total_tickets > 0
        else 0.0,
        cancellation_rate=round((cancelled / total_tickets) * 100.0, 2)
        if total_tickets > 0
        else 0.0,
        store_comparisons=comparisons,
        daily_trend=daily_trend,
    )


async def get_store_analytics(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> StoreAnalyticsResponse:
    await verify_store_access(db, user, store_id, Permission.ANALYTICS_STORE)
    start_dt, end_dt = _date_bounds(start_date, end_date)

    is_sqlite = _is_sqlite(db)
    stmt = select(
        func.count(QueueTicket.id).label("total"),
        func.count(case((QueueTicket.status == QueueStatus.SEATED, 1))).label("served"),
        func.count(case((QueueTicket.status == QueueStatus.CANCELLED, 1))).label("cancelled"),
        func.count(case((QueueTicket.status == QueueStatus.SKIPPED, 1))).label("skipped"),
        func.count(case((QueueTicket.status == QueueStatus.EXPIRED, 1))).label("expired"),
        func.coalesce(func.avg(_wait_minutes_expr(is_sqlite)), 0.0).label("avg_wait"),
        func.coalesce(func.avg(QueueTicket.party_size), 0.0).label("avg_party"),
    ).where(QueueTicket.store_id == store_id)
    if start_dt is not None:
        stmt = stmt.where(QueueTicket.joined_at >= start_dt)
    if end_dt is not None:
        stmt = stmt.where(QueueTicket.joined_at <= end_dt)

    agg = (await db.execute(stmt)).one()
    total = int(agg.total)
    served = int(agg.served)
    cancelled = int(agg.cancelled)

    daily_trend = await _aggregate_time_series(
        db, trunc_unit="day", store_ids=[store_id], start_dt=start_dt, end_dt=end_dt
    )
    monthly_trend = await _aggregate_time_series(
        db, trunc_unit="month", store_ids=[store_id], start_dt=start_dt, end_dt=end_dt
    )

    return StoreAnalyticsResponse(
        store_id=store_id,
        queue_volume=total,
        customers_served=served,
        cancelled_count=cancelled,
        skipped_count=int(agg.skipped),
        expired_count=int(agg.expired),
        average_waiting_time_minutes=round(float(agg.avg_wait or 0.0), 2),
        average_party_size=round(float(agg.avg_party or 0.0), 2),
        completion_rate=round((served / total) * 100.0, 2) if total > 0 else 0.0,
        cancellation_rate=round((cancelled / total) * 100.0, 2) if total > 0 else 0.0,
        daily_trend=daily_trend,
        monthly_trend=monthly_trend,
    )


async def get_store_queue_realtime_analytics(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
) -> StoreQueueRealtimeAnalyticsResponse:
    access = await verify_store_access(db, user, store_id, Permission.ANALYTICS_STORE)
    local_today = get_store_local_date(access.store.timezone)

    active_rows = dict(
        (
            await db.execute(
                select(QueueTicket.status, func.count(QueueTicket.id))
                .where(
                    QueueTicket.store_id == store_id,
                    QueueTicket.status.in_([QueueStatus.WAITING, QueueStatus.NOTIFIED]),
                )
                .group_by(QueueTicket.status)
            )
        ).all()
    )
    today_rows = dict(
        (
            await db.execute(
                select(QueueTicket.status, func.count(QueueTicket.id))
                .where(
                    QueueTicket.store_id == store_id,
                    QueueTicket.queue_date == local_today,
                )
                .group_by(QueueTicket.status)
            )
        ).all()
    )
    table_rows = dict(
        (
            await db.execute(
                select(RestaurantTable.status, func.count(RestaurantTable.id))
                .where(RestaurantTable.store_id == store_id)
                .group_by(RestaurantTable.status)
            )
        ).all()
    )

    is_sqlite = _is_sqlite(db)
    now = utc_now()
    if is_sqlite:
        now_str = now.astimezone(UTC).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
        current_wait_expr = (
            func.julianday(now_str) - func.julianday(QueueTicket.joined_at)
        ) * 1440.0
    else:
        current_wait_expr = func.extract("epoch", now - QueueTicket.joined_at) / 60.0

    avg_current_wait = await db.scalar(
        select(
            func.coalesce(
                func.avg(current_wait_expr),
                0.0,
            )
        ).where(
            QueueTicket.store_id == store_id,
            QueueTicket.status == QueueStatus.WAITING,
        )
    )

    return StoreQueueRealtimeAnalyticsResponse(
        store_id=store_id,
        waiting_count=int(active_rows.get(QueueStatus.WAITING, 0)),
        notified_count=int(active_rows.get(QueueStatus.NOTIFIED, 0)),
        seated_today=int(today_rows.get(QueueStatus.SEATED, 0)),
        cancelled_today=int(today_rows.get(QueueStatus.CANCELLED, 0)),
        skipped_today=int(today_rows.get(QueueStatus.SKIPPED, 0)),
        available_tables=int(table_rows.get(TableStatus.AVAILABLE, 0)),
        occupied_tables=int(table_rows.get(TableStatus.OCCUPIED, 0)),
        reserved_tables=int(table_rows.get(TableStatus.RESERVED_FOR_QUEUE, 0)),
        average_current_wait_minutes=round(max(0.0, float(avg_current_wait or 0.0)), 2),
    )


async def get_store_peak_hours(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[PeakHourPoint]:
    await verify_store_access(db, user, store_id, Permission.ANALYTICS_STORE)
    start_dt, end_dt = _date_bounds(start_date, end_date)

    is_sqlite = _is_sqlite(db)
    hour_expr = (
        func.cast(func.strftime("%H", QueueTicket.joined_at), Integer).label("hour_num")
        if is_sqlite
        else func.extract("hour", QueueTicket.joined_at).label("hour_num")
    )
    stmt = (
        select(
            hour_expr,
            func.count(QueueTicket.id).label("tickets"),
            func.coalesce(func.sum(QueueTicket.party_size), 0).label("guests"),
            func.coalesce(func.avg(_wait_minutes_expr(is_sqlite)), 0.0).label("avg_wait"),
        )
        .where(QueueTicket.store_id == store_id)
        .group_by(hour_expr)
        .order_by(hour_expr.asc())
    )
    if start_dt is not None:
        stmt = stmt.where(QueueTicket.joined_at >= start_dt)
    if end_dt is not None:
        stmt = stmt.where(QueueTicket.joined_at <= end_dt)

    rows = (await db.execute(stmt)).all()
    return [
        PeakHourPoint(
            hour=f"{int(row.hour_num):02d}:00",
            tickets=int(row.tickets),
            guests=int(row.guests),
            average_wait_minutes=round(float(row.avg_wait or 0.0), 2),
        )
        for row in rows
    ]
