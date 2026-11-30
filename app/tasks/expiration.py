from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.enums import QueueEventType, QueueStatus, TableAssignmentStatus, TableStatus
from app.models.queue import QueueEvent, QueueTicket
from app.models.store import StoreSettings
from app.models.table import RestaurantTable, TableAssignment
from app.utils.time import utc_now
from app.websocket.manager import ws_manager

logger = logging.getLogger("queuemate.expiration")


async def expire_stale_tickets_once(db: AsyncSession) -> int:
    """
    Expire stale NOTIFIED and WAITING tickets transactionally.

    Uses SELECT ... FOR UPDATE SKIP LOCKED so multiple workers can safely run
    expiration sweeps without double-processing tickets.
    """
    settings = get_settings()
    now = utc_now()
    waiting_cutoff = now - timedelta(minutes=settings.DEFAULT_WAITING_EXPIRE_MINUTES)

    store_settings_rows = list(await db.scalars(select(StoreSettings)))
    expire_by_store = {s.store_id: s.auto_expire_minutes for s in store_settings_rows}

    candidates = list(
        await db.scalars(
            select(QueueTicket)
            .where(QueueTicket.status.in_([QueueStatus.NOTIFIED, QueueStatus.WAITING]))
            .with_for_update(skip_locked=True)
        )
    )

    expired_events: list[tuple[str, str, str]] = []
    for ticket in candidates:
        should_expire = False
        reason = ""
        if ticket.status == QueueStatus.NOTIFIED and ticket.notified_at is not None:
            hold_minutes = expire_by_store.get(ticket.store_id, 15)
            if ticket.notified_at + timedelta(minutes=hold_minutes) <= now:
                should_expire = True
                reason = f"Exceeded {hold_minutes}-minute notified hold window"
        elif ticket.status == QueueStatus.WAITING and ticket.joined_at <= waiting_cutoff:
            should_expire = True
            reason = f"Exceeded {settings.DEFAULT_WAITING_EXPIRE_MINUTES}-minute waiting window"

        if not should_expire:
            continue

        prev_status = ticket.status
        ticket.status = QueueStatus.EXPIRED
        ticket.expired_at = now
        ticket.estimated_wait_minutes = 0

        # Release any reserved tables held for this ticket
        assignments = list(
            await db.scalars(
                select(TableAssignment)
                .where(
                    TableAssignment.queue_ticket_id == ticket.id,
                    TableAssignment.status == TableAssignmentStatus.ACTIVE,
                )
                .with_for_update()
            )
        )
        for ta in assignments:
            ta.status = TableAssignmentStatus.RELEASED
            ta.released_at = now
            table = await db.scalar(
                select(RestaurantTable).where(RestaurantTable.id == ta.table_id).with_for_update()
            )
            if table is not None and table.status == TableStatus.RESERVED_FOR_QUEUE:
                table.status = TableStatus.AVAILABLE

        db.add(
            QueueEvent(
                queue_ticket_id=ticket.id,
                event_type=QueueEventType.EXPIRED,
                previous_status=prev_status,
                new_status=QueueStatus.EXPIRED,
                performed_by=None,
                actor_name="System Expiration Worker",
                actor_role="SYSTEM",
                metadata_json={"reason": reason},
            )
        )
        expired_events.append(
            (str(ticket.store_id), ticket.tracking_token_hash, ticket.queue_number)
        )

    if expired_events:
        await db.commit()
        for store_id, token_hash, queue_number in expired_events:
            await ws_manager.publish_store_event(
                store_id,
                "queue.customer_expired",
                {"queue_number": queue_number, "status": QueueStatus.EXPIRED.value},
            )
            await ws_manager.publish_customer_event(
                token_hash,
                "queue.status_changed",
                {"queue_number": queue_number, "status": QueueStatus.EXPIRED.value},
            )
        logger.info(
            "Expired stale queue tickets", extra={"context": {"count": len(expired_events)}}
        )

    return len(expired_events)


class ExpirationWorker:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        settings = get_settings()
        if not settings.ENABLE_BACKGROUND_EXPIRATION_WORKER or self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(settings.EXPIRATION_CHECK_INTERVAL_SECONDS))
        logger.info(
            "Background queue expiration worker started",
            extra={"context": {"interval_seconds": settings.EXPIRATION_CHECK_INTERVAL_SECONDS}},
        )

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self, interval_seconds: int) -> None:
        while self._running:
            try:
                await asyncio.sleep(interval_seconds)
                session_factory = get_session_factory()
                async with session_factory() as session:
                    await expire_stale_tickets_once(session)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Queue expiration sweep failed",
                    extra={"context": {"error": type(exc).__name__}},
                )


expiration_worker = ExpirationWorker()
