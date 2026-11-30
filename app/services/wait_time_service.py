from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import QueueStatus, TableStatus
from app.models.queue import QueueTicket
from app.models.store import StoreSettings
from app.models.table import RestaurantTable
from app.utils.time import utc_now


@dataclass(slots=True)
class WaitEstimate:
    groups_ahead: int
    people_ahead: int
    estimated_wait_minutes: int
    basis: str


async def calculate_wait_estimate(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    party_size: int,
    reference_joined_at: datetime | None = None,
    exclude_ticket_id: uuid.UUID | None = None,
) -> WaitEstimate:
    """
    Transparent, configurable wait-time heuristic.

    Factors considered:
    - Store default_estimated_wait_minutes
    - Active waiting tickets ahead of this ticket
    - Party size and capacity-compatible tables
    - Currently available matching tables
    - Recent 24-hour average seating wait duration (if historical data exists)
    """
    settings_row = await db.scalar(select(StoreSettings).where(StoreSettings.store_id == store_id))
    default_per_group = settings_row.default_estimated_wait_minutes if settings_row else 5

    waiting_stmt = select(QueueTicket.party_size).where(
        QueueTicket.store_id == store_id,
        QueueTicket.status == QueueStatus.WAITING,
    )
    if exclude_ticket_id is not None:
        waiting_stmt = waiting_stmt.where(QueueTicket.id != exclude_ticket_id)
    if reference_joined_at is not None:
        waiting_stmt = waiting_stmt.where(QueueTicket.joined_at < reference_joined_at)

    waiting_parties = list(await db.scalars(waiting_stmt))
    groups_ahead = len(waiting_parties)
    people_ahead = sum(waiting_parties)

    tables = list(
        await db.scalars(
            select(RestaurantTable).where(
                RestaurantTable.store_id == store_id,
                RestaurantTable.status != TableStatus.INACTIVE,
            )
        )
    )
    compatible_tables = [t for t in tables if t.capacity >= party_size]
    available_compatible = [t for t in compatible_tables if t.status == TableStatus.AVAILABLE]

    # Historical average wait in minutes over past 24 hours (clamped to avoid outliers)
    since = utc_now() - timedelta(hours=24)
    duration_seconds = (
        (func.julianday(QueueTicket.seated_at) - func.julianday(QueueTicket.joined_at)) * 86400.0
        if db.get_bind().dialect.name == "sqlite"
        else func.extract("epoch", QueueTicket.seated_at - QueueTicket.joined_at)
    )
    avg_hist_seconds = await db.scalar(
        select(func.avg(duration_seconds)).where(
            QueueTicket.store_id == store_id,
            QueueTicket.status == QueueStatus.SEATED,
            QueueTicket.seated_at.is_not(None),
            QueueTicket.seated_at >= since,
        )
    )

    per_group_minutes = float(default_per_group)
    basis = "configured_store_default"
    if avg_hist_seconds is not None and avg_hist_seconds > 0:
        hist_minutes = max(2.0, min(60.0, float(avg_hist_seconds) / 60.0))
        # Blend 50% store default with 50% recent observed average
        per_group_minutes = (per_group_minutes + hist_minutes) / 2.0
        basis = "blended_default_and_recent_history"

    if groups_ahead == 0 and available_compatible:
        return WaitEstimate(
            groups_ahead=0,
            people_ahead=0,
            estimated_wait_minutes=max(1, min(3, default_per_group)),
            basis=f"{basis}_table_available",
        )

    # Parallelism factor: more compatible tables reduce effective queue wait per party
    parallel_tables = max(1, min(len(compatible_tables), 4)) if compatible_tables else 1
    party_factor = 1.0 if party_size <= 4 else 1.25
    raw_minutes = ((groups_ahead + 1) * per_group_minutes * party_factor) / (
        1.0 + (parallel_tables - 1) * 0.25
    )
    if available_compatible:
        raw_minutes = max(2.0, raw_minutes - per_group_minutes * 0.5)

    estimated = max(2, int(round(raw_minutes)))
    return WaitEstimate(
        groups_ahead=groups_ahead,
        people_ahead=people_ahead,
        estimated_wait_minutes=estimated,
        basis=basis,
    )
