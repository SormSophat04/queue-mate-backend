from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    InvalidQueueTransitionError,
    NotFoundError,
)
from app.core.permissions import Permission, UserRole
from app.core.security import generate_opaque_token, hash_token
from app.db.dependencies import RequestContext, verify_store_access
from app.models.business import Business
from app.models.enums import (
    BusinessStatus,
    NotificationChannel,
    NotificationDeliveryStatus,
    NotificationType,
    QRCodeStatus,
    QueueEventType,
    QueueResetPolicy,
    QueueStatus,
    StoreStatus,
    TableAssignmentStatus,
    TableStatus,
)
from app.models.notification import Notification, PushSubscription, TicketPushSubscription
from app.models.queue import QueueCounter, QueueEvent, QueueTicket
from app.models.store import Store, StoreSettings
from app.models.table import RestaurantTable, TableAssignment
from app.models.user import User
from app.notifications.webpush import schedule_push_delivery
from app.schemas.queue import (
    NotifyTicketRequest,
    PublicQueueEventResponse,
    PublicTicketStatusResponse,
    PushSubscriptionStatusResponse,
    QueueJoinRequest,
    QueueJoinResponse,
    QueueTicketResponse,
    RegisterPushSubscriptionRequest,
    SeatTicketRequest,
    StoreQueueListResponse,
    StoreQueueSummary,
)
from app.services.audit_service import record_audit_log
from app.services.qr_service import resolve_public_qr_token
from app.services.subscription_service import enforce_monthly_ticket_limit
from app.services.wait_time_service import calculate_wait_estimate
from app.utils.time import get_store_local_date, utc_now
from app.websocket.manager import ws_manager

ALLOWED_QUEUE_TRANSITIONS: dict[QueueStatus, frozenset[QueueStatus]] = {
    QueueStatus.WAITING: frozenset(
        {QueueStatus.NOTIFIED, QueueStatus.CANCELLED, QueueStatus.EXPIRED}
    ),
    QueueStatus.NOTIFIED: frozenset(
        {
            QueueStatus.SEATED,
            QueueStatus.WAITING,
            QueueStatus.SKIPPED,
            QueueStatus.CANCELLED,
            QueueStatus.EXPIRED,
        }
    ),
    QueueStatus.SKIPPED: frozenset(
        {QueueStatus.NOTIFIED, QueueStatus.CANCELLED, QueueStatus.EXPIRED}
    ),
    QueueStatus.SEATED: frozenset(),
    QueueStatus.CANCELLED: frozenset(),
    QueueStatus.EXPIRED: frozenset(),
}

TERMINAL_STATUSES: frozenset[QueueStatus] = frozenset(
    {QueueStatus.SEATED, QueueStatus.CANCELLED, QueueStatus.EXPIRED}
)

_NEVER_RESET_DATE = date(1970, 1, 1)


def validate_queue_transition(current: QueueStatus, target: QueueStatus) -> None:
    if target not in ALLOWED_QUEUE_TRANSITIONS[current]:
        raise InvalidQueueTransitionError(
            f"Cannot transition queue ticket from {current.value} to {target.value}.",
            details={"current_status": current.value, "target_status": target.value},
        )


async def _next_queue_number(
    db: AsyncSession,
    *,
    store_id: uuid.UUID,
    queue_date: date,
    prefix: str,
) -> str:
    """Atomically increment per-store/date/prefix counter using ON CONFLICT DO UPDATE."""
    now = utc_now()
    values = {
        "id": uuid.uuid4(),
        "store_id": store_id,
        "queue_date": queue_date,
        "prefix": prefix,
        "last_number": 1,
        "updated_at": now,
    }
    update_set = {
        "last_number": QueueCounter.last_number + 1,
        "updated_at": now,
    }
    if db.get_bind().dialect.name == "sqlite":
        stmt = (
            sqlite_insert(QueueCounter)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["store_id", "queue_date", "prefix"],
                set_=update_set,
            )
            .returning(QueueCounter.last_number)
        )
    else:
        stmt = (
            pg_insert(QueueCounter)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["store_id", "queue_date", "prefix"],
                set_=update_set,
            )
            .returning(QueueCounter.last_number)
        )
    seq = await db.scalar(stmt)
    assert seq is not None
    return f"{prefix}-{int(seq):03d}"


async def _hydrate_tickets(
    db: AsyncSession, tickets: list[QueueTicket]
) -> list[QueueTicketResponse]:
    if not tickets:
        return []
    ticket_ids = [t.id for t in tickets]
    rows = (
        await db.execute(
            select(
                TableAssignment.queue_ticket_id, RestaurantTable.id, RestaurantTable.table_number
            )
            .join(RestaurantTable, RestaurantTable.id == TableAssignment.table_id)
            .where(
                TableAssignment.queue_ticket_id.in_(ticket_ids),
                TableAssignment.status == TableAssignmentStatus.ACTIVE,
            )
        )
    ).all()
    table_by_ticket = {tid: (table_id, table_num) for tid, table_id, table_num in rows}

    results: list[QueueTicketResponse] = []
    for t in tickets:
        item = QueueTicketResponse.model_validate(t)
        assigned = table_by_ticket.get(t.id)
        if assigned:
            item.assigned_table_id, item.assigned_table_number = assigned
        results.append(item)
    return results


async def _release_ticket_active_tables(
    db: AsyncSession,
    ticket_id: uuid.UUID,
) -> list[uuid.UUID]:
    now = utc_now()
    assignments = list(
        await db.scalars(
            select(TableAssignment)
            .where(
                TableAssignment.queue_ticket_id == ticket_id,
                TableAssignment.status == TableAssignmentStatus.ACTIVE,
            )
            .with_for_update()
        )
    )
    released_table_ids: list[uuid.UUID] = []
    for ta in assignments:
        ta.status = TableAssignmentStatus.RELEASED
        ta.released_at = now
        table = await db.scalar(
            select(RestaurantTable).where(RestaurantTable.id == ta.table_id).with_for_update()
        )
        if table is not None and table.status == TableStatus.RESERVED_FOR_QUEUE:
            table.status = TableStatus.AVAILABLE
            released_table_ids.append(table.id)
    return released_table_ids


async def _broadcast_waiting_positions(db: AsyncSession, store_id: uuid.UUID) -> None:
    """Recalculate and broadcast live queue position & wait updates to waiting customer trackers."""
    waiting = list(
        await db.scalars(
            select(QueueTicket)
            .where(QueueTicket.store_id == store_id, QueueTicket.status == QueueStatus.WAITING)
            .order_by(QueueTicket.joined_at.asc())
        )
    )
    if not waiting:
        return

    people_so_far = 0
    for idx, ticket in enumerate(waiting):
        est = await calculate_wait_estimate(
            db,
            store_id=store_id,
            party_size=ticket.party_size,
            reference_joined_at=ticket.joined_at,
            exclude_ticket_id=ticket.id,
        )
        await ws_manager.publish_customer_event(
            ticket.tracking_token_hash,
            "queue.position_changed",
            {
                "queue_number": ticket.queue_number,
                "groups_ahead": idx,
                "people_ahead": people_so_far,
                "estimated_wait_minutes": est.estimated_wait_minutes,
            },
        )
        people_so_far += ticket.party_size


async def join_queue(
    db: AsyncSession,
    payload: QueueJoinRequest,
    *,
    staff_user: User | None,
    ctx: RequestContext,
) -> QueueJoinResponse:
    store: Store
    settings_row: StoreSettings | None
    actor_name: str
    actor_role: str
    performed_by: uuid.UUID | None = None

    if payload.qr_token:
        qr, store, _business, settings_row = await resolve_public_qr_token(
            db, payload.qr_token, increment_scan=True
        )
        if qr.status != QRCodeStatus.ACTIVE:
            raise BadRequestError("This store's QR check-in is currently paused.", code="QR_PAUSED")
        if store.status in (StoreStatus.CLOSED, StoreStatus.INACTIVE, StoreStatus.PAUSED):
            raise BadRequestError(
                "This store is currently not accepting new queue tickets.",
                code="STORE_QUEUE_CLOSED",
            )
        if settings_row and not settings_row.allow_guest_queue:
            raise BadRequestError(
                "Self-service queue registration is disabled for this store.",
                code="GUEST_QUEUE_DISABLED",
            )
        actor_role = UserRole.CUSTOMER.value
        actor_name = payload.customer_name.strip() if payload.customer_name else "Guest"
    elif payload.store_id and staff_user is not None:
        access = await verify_store_access(
            db, staff_user, payload.store_id, Permission.QUEUE_OPERATE
        )
        store = access.store
        business = await db.get(Business, store.business_id)
        if business is None or business.status != BusinessStatus.ACTIVE:
            raise BadRequestError("Business is not active.", code="BUSINESS_INACTIVE")
        if store.status in (StoreStatus.CLOSED, StoreStatus.INACTIVE):
            raise BadRequestError("Store is closed or inactive.", code="STORE_QUEUE_CLOSED")
        settings_row = await db.scalar(
            select(StoreSettings).where(StoreSettings.store_id == store.id)
        )
        performed_by = staff_user.id
        actor_name = staff_user.full_name
        actor_role = access.role.value
    else:
        raise BadRequestError(
            "Provide a valid qr_token for customer check-in or authenticate as staff with store_id.",
            code="JOIN_CONTEXT_REQUIRED",
        )

    require_phone = settings_row.require_customer_phone if settings_row else True
    require_name = settings_row.require_customer_name if settings_row else False

    cleaned_phone = payload.customer_phone.strip() if payload.customer_phone else None
    cleaned_name = payload.customer_name.strip() if payload.customer_name else None

    if require_phone and not cleaned_phone:
        raise BadRequestError("A valid customer phone number is required.", code="PHONE_REQUIRED")
    if require_name and not cleaned_name:
        raise BadRequestError("Customer name is required for this store.", code="NAME_REQUIRED")

    await enforce_monthly_ticket_limit(db, store.business_id)

    max_queue_size = settings_row.maximum_queue_size if settings_row else 50
    active_waiting = (
        await db.scalar(
            select(func.count(QueueTicket.id)).where(
                QueueTicket.store_id == store.id,
                QueueTicket.status == QueueStatus.WAITING,
            )
        )
        or 0
    )
    if active_waiting >= max_queue_size:
        raise ConflictError(
            "The waiting queue has reached its maximum capacity. Please check back shortly.",
            code="QUEUE_FULL",
            details={"maximum_queue_size": max_queue_size},
        )

    prefix = (settings_row.queue_prefix if settings_row else "A").upper()
    reset_policy = settings_row.queue_reset_policy if settings_row else QueueResetPolicy.DAILY
    queue_date = (
        _NEVER_RESET_DATE
        if reset_policy == QueueResetPolicy.NEVER
        else get_store_local_date(store.timezone)
    )

    queue_number = await _next_queue_number(
        db, store_id=store.id, queue_date=queue_date, prefix=prefix
    )
    raw_tracking_token = generate_opaque_token(32)
    tracking_hash = hash_token(raw_tracking_token)
    now = utc_now()

    estimate = await calculate_wait_estimate(db, store_id=store.id, party_size=payload.party_size)
    display_name = cleaned_name or f"Guest {queue_number}"

    ticket = QueueTicket(
        store_id=store.id,
        queue_date=queue_date,
        queue_number=queue_number,
        customer_name=display_name,
        customer_phone=cleaned_phone,
        country_code=payload.country_code.strip() or "+1",
        party_size=payload.party_size,
        notes=payload.notes.strip() if payload.notes else None,
        tracking_token_hash=tracking_hash,
        status=QueueStatus.WAITING,
        joined_at=now,
        estimated_wait_minutes=estimate.estimated_wait_minutes,
        notification_attempts=0,
    )
    db.add(ticket)
    await db.flush()

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.JOINED,
            previous_status=None,
            new_status=QueueStatus.WAITING,
            performed_by=performed_by,
            actor_name=display_name if performed_by is None else actor_name,
            actor_role=actor_role,
            metadata_json={
                "party_size": ticket.party_size,
                "source": "qr" if payload.qr_token else "staff",
            },
        )
    )

    if settings_row is None or settings_row.notify_on_join:
        db.add(
            Notification(
                store_id=store.id,
                queue_ticket_id=ticket.id,
                notification_type=NotificationType.QUEUE_JOINED,
                channel=NotificationChannel.IN_APP,
                title=f"Queue ticket {queue_number} confirmed",
                body=f"Welcome to {store.name}! Your estimated wait is ~{estimate.estimated_wait_minutes} minutes.",
                delivery_status=NotificationDeliveryStatus.DELIVERED,
                sent_at=now,
            )
        )

    await db.commit()
    await db.refresh(ticket)

    hydrated = (await _hydrate_tickets(db, [ticket]))[0]
    await ws_manager.publish_store_event(
        str(store.id),
        "queue.customer_joined",
        hydrated.model_dump(mode="json"),
    )

    app_settings = get_settings()
    return QueueJoinResponse(
        ticket=hydrated,
        tracking_token=raw_tracking_token,
        tracking_url=f"{app_settings.FRONTEND_URL}/queue/{raw_tracking_token}",
        groups_ahead=estimate.groups_ahead,
        people_ahead=estimate.people_ahead,
        estimated_wait_minutes=estimate.estimated_wait_minutes,
    )


async def list_store_queue(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    *,
    status_filter: QueueStatus | None = None,
    search: str | None = None,
    min_party_size: int | None = None,
    max_party_size: int | None = None,
    queue_date: date | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[StoreQueueListResponse, int]:
    await verify_store_access(db, user, store_id, Permission.QUEUE_READ)

    summary_stmt = (
        select(QueueTicket.status, func.count(QueueTicket.id))
        .where(QueueTicket.store_id == store_id)
        .group_by(QueueTicket.status)
    )
    if queue_date is not None:
        summary_stmt = summary_stmt.where(QueueTicket.queue_date == queue_date)
    counts_raw = dict((await db.execute(summary_stmt)).all())
    summary = StoreQueueSummary(
        total=sum(int(v) for v in counts_raw.values()),
        waiting=int(counts_raw.get(QueueStatus.WAITING, 0)),
        notified=int(counts_raw.get(QueueStatus.NOTIFIED, 0)),
        seated=int(counts_raw.get(QueueStatus.SEATED, 0)),
        skipped=int(counts_raw.get(QueueStatus.SKIPPED, 0)),
        cancelled=int(counts_raw.get(QueueStatus.CANCELLED, 0)),
        expired=int(counts_raw.get(QueueStatus.EXPIRED, 0)),
    )

    stmt = select(QueueTicket).where(QueueTicket.store_id == store_id)
    count_stmt = select(func.count(QueueTicket.id)).where(QueueTicket.store_id == store_id)

    if status_filter is not None:
        stmt = stmt.where(QueueTicket.status == status_filter)
        count_stmt = count_stmt.where(QueueTicket.status == status_filter)
    if queue_date is not None:
        stmt = stmt.where(QueueTicket.queue_date == queue_date)
        count_stmt = count_stmt.where(QueueTicket.queue_date == queue_date)
    if min_party_size is not None:
        stmt = stmt.where(QueueTicket.party_size >= min_party_size)
        count_stmt = count_stmt.where(QueueTicket.party_size >= min_party_size)
    if max_party_size is not None:
        stmt = stmt.where(QueueTicket.party_size <= max_party_size)
        count_stmt = count_stmt.where(QueueTicket.party_size <= max_party_size)
    if search:
        pattern = f"%{search.strip()}%"
        cond = (
            QueueTicket.queue_number.ilike(pattern)
            | QueueTicket.customer_name.ilike(pattern)
            | QueueTicket.customer_phone.ilike(pattern)
        )
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = await db.scalar(count_stmt) or 0
    rows = list(
        await db.scalars(
            stmt.order_by(QueueTicket.joined_at.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    hydrated = await _hydrate_tickets(db, rows)
    return StoreQueueListResponse(summary=summary, tickets=hydrated), int(total)


async def _get_ticket_with_access(
    db: AsyncSession,
    user: User,
    ticket_id: uuid.UUID,
    permission: Permission,
    *,
    for_update: bool = False,
):
    stmt = select(QueueTicket).where(QueueTicket.id == ticket_id)
    if for_update:
        stmt = stmt.with_for_update()
    ticket = await db.scalar(stmt)
    if ticket is None:
        raise NotFoundError("Queue ticket not found", code="TICKET_NOT_FOUND")
    access = await verify_store_access(db, user, ticket.store_id, permission)
    return ticket, access


async def get_ticket(db: AsyncSession, user: User, ticket_id: uuid.UUID) -> QueueTicketResponse:
    ticket, _ = await _get_ticket_with_access(db, user, ticket_id, Permission.QUEUE_READ)
    return (await _hydrate_tickets(db, [ticket]))[0]


async def get_ticket_events(db: AsyncSession, user: User, ticket_id: uuid.UUID) -> list[QueueEvent]:
    ticket, _ = await _get_ticket_with_access(db, user, ticket_id, Permission.QUEUE_READ)
    return list(
        await db.scalars(
            select(QueueEvent)
            .where(QueueEvent.queue_ticket_id == ticket.id)
            .order_by(QueueEvent.created_at.asc())
        )
    )


async def get_store_events(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    *,
    limit: int = 30,
) -> list[dict]:
    await verify_store_access(db, user, store_id, Permission.QUEUE_READ)
    rows = (
        await db.execute(
            select(QueueEvent, QueueTicket.queue_number, QueueTicket.customer_name)
            .join(QueueTicket, QueueEvent.queue_ticket_id == QueueTicket.id)
            .where(QueueTicket.store_id == store_id)
            .order_by(QueueEvent.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": str(ev.id),
            "queue_ticket_id": str(ev.queue_ticket_id),
            "store_id": str(store_id),
            "queue_number": queue_number,
            "customer_name": customer_name or f"Guest {queue_number}",
            "event_type": ev.event_type.value,
            "previous_status": ev.previous_status.value if ev.previous_status else None,
            "new_status": ev.new_status.value,
            "performed_by": str(ev.performed_by) if ev.performed_by else None,
            "actor_name": ev.actor_name,
            "actor_role": ev.actor_role,
            "metadata": ev.metadata_json or {},
            "created_at": ev.created_at.isoformat(),
        }
        for ev, queue_number, customer_name in rows
    ]


async def notify_ticket(
    db: AsyncSession,
    user: User,
    ticket_id: uuid.UUID,
    payload: NotifyTicketRequest,
    ctx: RequestContext,
) -> QueueTicketResponse:
    ticket, access = await _get_ticket_with_access(
        db, user, ticket_id, Permission.QUEUE_OPERATE, for_update=True
    )
    validate_queue_transition(ticket.status, QueueStatus.NOTIFIED)

    reserved_table: RestaurantTable | None = None
    now = utc_now()

    if payload.reserve_table_id is not None:
        reserved_table = await db.scalar(
            select(RestaurantTable)
            .where(
                RestaurantTable.id == payload.reserve_table_id,
                RestaurantTable.store_id == ticket.store_id,
            )
            .with_for_update()
        )
        if reserved_table is None:
            raise NotFoundError("Selected table not found in this store", code="TABLE_NOT_FOUND")
        if reserved_table.status != TableStatus.AVAILABLE:
            raise ConflictError(
                f"Table '{reserved_table.table_number}' is not available to reserve."
            )
        if reserved_table.capacity < ticket.party_size:
            raise BadRequestError(
                f"Table '{reserved_table.table_number}' capacity ({reserved_table.capacity}) is too small for party of {ticket.party_size}."
            )
        reserved_table.status = TableStatus.RESERVED_FOR_QUEUE
        db.add(
            TableAssignment(
                table_id=reserved_table.id,
                queue_ticket_id=ticket.id,
                assigned_by=user.id,
                assigned_at=now,
                status=TableAssignmentStatus.ACTIVE,
            )
        )

    previous_status = ticket.status
    ticket.status = QueueStatus.NOTIFIED
    ticket.notified_at = now
    ticket.estimated_wait_minutes = 0
    ticket.notification_attempts += 1
    ticket.customer_acknowledged = False

    settings_row = await db.scalar(
        select(StoreSettings).where(StoreSettings.store_id == ticket.store_id)
    )
    ready_msg = payload.custom_message or (
        settings_row.ready_message
        if settings_row
        else "Your table is ready—please check in with the host desk."
    )

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.NOTIFIED,
            previous_status=previous_status,
            new_status=QueueStatus.NOTIFIED,
            performed_by=user.id,
            actor_name=user.full_name,
            actor_role=access.role.value,
            metadata_json={
                "attempt": ticket.notification_attempts,
                "reserved_table_id": str(reserved_table.id) if reserved_table else None,
            },
        )
    )

    notification = Notification(
        store_id=ticket.store_id,
        queue_ticket_id=ticket.id,
        notification_type=NotificationType.TABLE_READY,
        channel=NotificationChannel.WEB_PUSH,
        title=f"Table Ready — {ticket.queue_number} at {access.store.name}",
        body=ready_msg,
        delivery_status=NotificationDeliveryStatus.PENDING,
    )
    db.add(notification)
    await db.flush()

    await record_audit_log(
        db,
        action="QUEUE_TICKET_NOTIFIED",
        resource_type="QueueTicket",
        resource_id=ticket.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=ticket.store_id,
        metadata={"queue_number": ticket.queue_number, "attempt": ticket.notification_attempts},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(ticket)

    hydrated = (await _hydrate_tickets(db, [ticket]))[0]
    await ws_manager.publish_store_event(
        str(ticket.store_id), "queue.customer_notified", hydrated.model_dump(mode="json")
    )
    await ws_manager.publish_customer_event(
        ticket.tracking_token_hash,
        "queue.table_ready",
        {
            "queue_number": ticket.queue_number,
            "status": ticket.status.value,
            "store_name": access.store.name,
            "table_number": reserved_table.table_number if reserved_table else None,
            "message": ready_msg,
            "notified_at": now.isoformat(),
            "tag": f"queuemate-ready-{ticket.queue_number}",
        },
    )
    await _broadcast_waiting_positions(db, ticket.store_id)

    if settings_row is None or settings_row.notification_enabled:
        app_cfg = get_settings()
        schedule_push_delivery(
            notification.id,
            {
                "type": NotificationType.TABLE_READY.value,
                "title": notification.title,
                "body": notification.body,
                "queue_number": ticket.queue_number,
                "store_name": access.store.name,
                "notified_at": now.isoformat(),
                "tag": f"queuemate-ready-{ticket.queue_number}",
                "url": f"{app_cfg.FRONTEND_URL}/queue",
            },
        )

    return hydrated


async def recall_ticket(
    db: AsyncSession,
    user: User,
    ticket_id: uuid.UUID,
    ctx: RequestContext,
) -> QueueTicketResponse:
    ticket, access = await _get_ticket_with_access(
        db, user, ticket_id, Permission.QUEUE_OPERATE, for_update=True
    )
    if ticket.status not in (QueueStatus.NOTIFIED, QueueStatus.SKIPPED):
        raise InvalidQueueTransitionError(
            f"Only NOTIFIED or SKIPPED tickets can be recalled (current status: {ticket.status.value}).",
            details={"current_status": ticket.status.value},
        )

    now = utc_now()
    prev_status = ticket.status
    ticket.status = QueueStatus.NOTIFIED
    ticket.notified_at = now
    ticket.notification_attempts += 1
    ticket.customer_acknowledged = False

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.RECALLED,
            previous_status=prev_status,
            new_status=QueueStatus.NOTIFIED,
            performed_by=user.id,
            actor_name=user.full_name,
            actor_role=access.role.value,
            metadata_json={"attempt": ticket.notification_attempts},
        )
    )

    notification = Notification(
        store_id=ticket.store_id,
        queue_ticket_id=ticket.id,
        notification_type=NotificationType.RECALL,
        channel=NotificationChannel.WEB_PUSH,
        title=f"Reminder #{ticket.notification_attempts} — {ticket.queue_number} at {access.store.name}",
        body=f"Ticket {ticket.queue_number}, your table is ready at {access.store.name}. Please check in now.",
        delivery_status=NotificationDeliveryStatus.PENDING,
    )
    db.add(notification)
    await db.flush()

    await record_audit_log(
        db,
        action="QUEUE_TICKET_RECALLED",
        resource_type="QueueTicket",
        resource_id=ticket.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=ticket.store_id,
        metadata={"queue_number": ticket.queue_number, "attempt": ticket.notification_attempts},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(ticket)

    hydrated = (await _hydrate_tickets(db, [ticket]))[0]
    await ws_manager.publish_store_event(
        str(ticket.store_id), "queue.customer_recalled", hydrated.model_dump(mode="json")
    )
    await ws_manager.publish_customer_event(
        ticket.tracking_token_hash,
        "queue.table_ready",
        {
            "queue_number": ticket.queue_number,
            "status": ticket.status.value,
            "store_name": access.store.name,
            "attempt": ticket.notification_attempts,
            "message": notification.body,
            "notified_at": now.isoformat(),
            "tag": f"queuemate-ready-{ticket.queue_number}",
        },
    )

    app_cfg = get_settings()
    schedule_push_delivery(
        notification.id,
        {
            "type": NotificationType.RECALL.value,
            "title": notification.title,
            "body": notification.body,
            "queue_number": ticket.queue_number,
            "store_name": access.store.name,
            "notified_at": now.isoformat(),
            "tag": f"queuemate-ready-{ticket.queue_number}",
            "url": f"{app_cfg.FRONTEND_URL}/queue",
        },
    )
    return hydrated


async def requeue_ticket(
    db: AsyncSession,
    user: User,
    ticket_id: uuid.UUID,
    ctx: RequestContext,
) -> QueueTicketResponse:
    ticket, access = await _get_ticket_with_access(
        db, user, ticket_id, Permission.QUEUE_OPERATE, for_update=True
    )
    validate_queue_transition(ticket.status, QueueStatus.WAITING)

    prev_status = ticket.status
    await _release_ticket_active_tables(db, ticket.id)

    ticket.status = QueueStatus.WAITING
    estimate = await calculate_wait_estimate(
        db, store_id=ticket.store_id, party_size=ticket.party_size, exclude_ticket_id=ticket.id
    )
    ticket.estimated_wait_minutes = estimate.estimated_wait_minutes

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.REQUEUED,
            previous_status=prev_status,
            new_status=QueueStatus.WAITING,
            performed_by=user.id,
            actor_name=user.full_name,
            actor_role=access.role.value,
            metadata_json={},
        )
    )
    await db.commit()
    await db.refresh(ticket)

    hydrated = (await _hydrate_tickets(db, [ticket]))[0]
    await ws_manager.publish_store_event(
        str(ticket.store_id), "queue.customer_recalled", hydrated.model_dump(mode="json")
    )
    await ws_manager.publish_customer_event(
        ticket.tracking_token_hash,
        "queue.status_changed",
        {"queue_number": ticket.queue_number, "status": QueueStatus.WAITING.value},
    )
    await _broadcast_waiting_positions(db, ticket.store_id)
    return hydrated


async def seat_ticket(
    db: AsyncSession,
    user: User,
    ticket_id: uuid.UUID,
    payload: SeatTicketRequest,
    ctx: RequestContext,
) -> QueueTicketResponse:
    ticket, access = await _get_ticket_with_access(
        db, user, ticket_id, Permission.QUEUE_OPERATE, for_update=True
    )
    validate_queue_transition(ticket.status, QueueStatus.SEATED)

    now = utc_now()
    existing_ticket_ta = await db.scalar(
        select(TableAssignment)
        .where(
            TableAssignment.queue_ticket_id == ticket.id,
            TableAssignment.status == TableAssignmentStatus.ACTIVE,
        )
        .with_for_update()
    )
    target_table_id = payload.table_id or (
        existing_ticket_ta.table_id if existing_ticket_ta else None
    )
    assigned_table: RestaurantTable | None = None

    if target_table_id is not None:
        assigned_table = await db.scalar(
            select(RestaurantTable)
            .where(
                RestaurantTable.id == target_table_id,
                RestaurantTable.store_id == ticket.store_id,
            )
            .with_for_update()
        )
        if assigned_table is None:
            raise NotFoundError("Selected table not found in this store", code="TABLE_NOT_FOUND")
        if assigned_table.status == TableStatus.INACTIVE:
            raise BadRequestError(
                f"Table '{assigned_table.table_number}' is inactive.", code="TABLE_INACTIVE"
            )
        if assigned_table.capacity < ticket.party_size:
            raise BadRequestError(
                f"Table '{assigned_table.table_number}' capacity ({assigned_table.capacity}) is smaller than party size ({ticket.party_size}).",
                code="INSUFFICIENT_TABLE_CAPACITY",
            )

        existing_table_ta = await db.scalar(
            select(TableAssignment)
            .where(
                TableAssignment.table_id == assigned_table.id,
                TableAssignment.status == TableAssignmentStatus.ACTIVE,
            )
            .with_for_update()
        )
        if existing_table_ta is not None and existing_table_ta.queue_ticket_id != ticket.id:
            raise ConflictError(
                f"Table '{assigned_table.table_number}' is already assigned to another active ticket.",
                code="TABLE_ALREADY_ASSIGNED",
            )
        if assigned_table.status == TableStatus.OCCUPIED and (
            existing_table_ta is None or existing_table_ta.queue_ticket_id != ticket.id
        ):
            raise ConflictError(
                f"Table '{assigned_table.table_number}' is currently occupied.",
                code="TABLE_OCCUPIED",
            )

        # Release any previously reserved different table for this ticket
        if existing_ticket_ta is not None and existing_ticket_ta.table_id != assigned_table.id:
            existing_ticket_ta.status = TableAssignmentStatus.RELEASED
            existing_ticket_ta.released_at = now
            old_table = await db.scalar(
                select(RestaurantTable)
                .where(RestaurantTable.id == existing_ticket_ta.table_id)
                .with_for_update()
            )
            if old_table is not None and old_table.status == TableStatus.RESERVED_FOR_QUEUE:
                old_table.status = TableStatus.AVAILABLE

        assigned_table.status = TableStatus.OCCUPIED
        if existing_table_ta is None:
            db.add(
                TableAssignment(
                    table_id=assigned_table.id,
                    queue_ticket_id=ticket.id,
                    assigned_by=user.id,
                    assigned_at=now,
                    status=TableAssignmentStatus.ACTIVE,
                )
            )

    prev_status = ticket.status
    ticket.status = QueueStatus.SEATED
    ticket.seated_at = now
    ticket.estimated_wait_minutes = 0
    ticket.customer_acknowledged = True

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.SEATED,
            previous_status=prev_status,
            new_status=QueueStatus.SEATED,
            performed_by=user.id,
            actor_name=user.full_name,
            actor_role=access.role.value,
            metadata_json={
                "table_id": str(assigned_table.id) if assigned_table else None,
                "table_number": assigned_table.table_number if assigned_table else None,
            },
        )
    )
    await record_audit_log(
        db,
        action="QUEUE_TICKET_SEATED",
        resource_type="QueueTicket",
        resource_id=ticket.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=ticket.store_id,
        metadata={
            "queue_number": ticket.queue_number,
            "table_number": assigned_table.table_number if assigned_table else None,
        },
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError(
            "Table was concurrently assigned to another ticket.",
            code="CONCURRENT_TABLE_ASSIGNMENT",
        ) from exc

    await db.refresh(ticket)
    hydrated = (await _hydrate_tickets(db, [ticket]))[0]
    await ws_manager.publish_store_event(
        str(ticket.store_id), "queue.customer_seated", hydrated.model_dump(mode="json")
    )
    if assigned_table is not None:
        await ws_manager.publish_store_event(
            str(ticket.store_id),
            "table.assigned",
            {
                "table_id": str(assigned_table.id),
                "table_number": assigned_table.table_number,
                "ticket_id": str(ticket.id),
                "queue_number": ticket.queue_number,
            },
        )
    await ws_manager.publish_customer_event(
        ticket.tracking_token_hash,
        "queue.status_changed",
        {
            "queue_number": ticket.queue_number,
            "status": QueueStatus.SEATED.value,
            "table_number": assigned_table.table_number if assigned_table else None,
        },
    )
    await _broadcast_waiting_positions(db, ticket.store_id)
    return hydrated


async def skip_ticket(
    db: AsyncSession,
    user: User,
    ticket_id: uuid.UUID,
    reason: str | None,
    ctx: RequestContext,
) -> QueueTicketResponse:
    ticket, access = await _get_ticket_with_access(
        db, user, ticket_id, Permission.QUEUE_OPERATE, for_update=True
    )
    validate_queue_transition(ticket.status, QueueStatus.SKIPPED)

    prev_status = ticket.status
    await _release_ticket_active_tables(db, ticket.id)
    ticket.status = QueueStatus.SKIPPED
    now = utc_now()

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.SKIPPED,
            previous_status=prev_status,
            new_status=QueueStatus.SKIPPED,
            performed_by=user.id,
            actor_name=user.full_name,
            actor_role=access.role.value,
            metadata_json={"reason": reason} if reason else {},
        )
    )
    db.add(
        Notification(
            store_id=ticket.store_id,
            queue_ticket_id=ticket.id,
            notification_type=NotificationType.QUEUE_SKIPPED,
            channel=NotificationChannel.IN_APP,
            title=f"Ticket {ticket.queue_number} skipped",
            body="Your turn was skipped. Please check with the host desk to be recalled.",
            delivery_status=NotificationDeliveryStatus.DELIVERED,
            sent_at=now,
        )
    )
    await record_audit_log(
        db,
        action="QUEUE_TICKET_SKIPPED",
        resource_type="QueueTicket",
        resource_id=ticket.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=ticket.store_id,
        metadata={"queue_number": ticket.queue_number, "reason": reason},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(ticket)

    hydrated = (await _hydrate_tickets(db, [ticket]))[0]
    await ws_manager.publish_store_event(
        str(ticket.store_id), "queue.customer_skipped", hydrated.model_dump(mode="json")
    )
    await ws_manager.publish_customer_event(
        ticket.tracking_token_hash,
        "queue.status_changed",
        {"queue_number": ticket.queue_number, "status": QueueStatus.SKIPPED.value},
    )
    return hydrated


async def cancel_ticket_by_staff(
    db: AsyncSession,
    user: User,
    ticket_id: uuid.UUID,
    reason: str | None,
    ctx: RequestContext,
) -> QueueTicketResponse:
    ticket, access = await _get_ticket_with_access(
        db, user, ticket_id, Permission.QUEUE_OPERATE, for_update=True
    )
    validate_queue_transition(ticket.status, QueueStatus.CANCELLED)

    prev_status = ticket.status
    now = utc_now()
    await _release_ticket_active_tables(db, ticket.id)
    ticket.status = QueueStatus.CANCELLED
    ticket.cancelled_at = now
    ticket.estimated_wait_minutes = 0

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.CANCELLED,
            previous_status=prev_status,
            new_status=QueueStatus.CANCELLED,
            performed_by=user.id,
            actor_name=user.full_name,
            actor_role=access.role.value,
            metadata_json={"cancelled_by": "staff", "reason": reason},
        )
    )
    db.add(
        Notification(
            store_id=ticket.store_id,
            queue_ticket_id=ticket.id,
            notification_type=NotificationType.QUEUE_CANCELLED,
            channel=NotificationChannel.IN_APP,
            title=f"Ticket {ticket.queue_number} cancelled",
            body=f"Your queue ticket {ticket.queue_number} at {access.store.name} has been cancelled.",
            delivery_status=NotificationDeliveryStatus.DELIVERED,
            sent_at=now,
        )
    )
    await record_audit_log(
        db,
        action="QUEUE_TICKET_CANCELLED",
        resource_type="QueueTicket",
        resource_id=ticket.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=ticket.store_id,
        metadata={"queue_number": ticket.queue_number, "reason": reason},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(ticket)

    hydrated = (await _hydrate_tickets(db, [ticket]))[0]
    await ws_manager.publish_store_event(
        str(ticket.store_id), "queue.customer_cancelled", hydrated.model_dump(mode="json")
    )
    await ws_manager.publish_customer_event(
        ticket.tracking_token_hash,
        "queue.cancelled",
        {"queue_number": ticket.queue_number, "status": QueueStatus.CANCELLED.value},
    )
    await _broadcast_waiting_positions(db, ticket.store_id)
    return hydrated


# --- Public Customer Tracking Operations ---


async def _find_ticket_by_tracking_token(
    db: AsyncSession,
    raw_token: str,
    *,
    for_update: bool = False,
) -> QueueTicket:
    digest = hash_token(raw_token.strip())
    stmt = select(QueueTicket).where(QueueTicket.tracking_token_hash == digest)
    if for_update:
        stmt = stmt.with_for_update()
    ticket = await db.scalar(stmt)
    if ticket is None:
        raise NotFoundError("Queue ticket not found.", code="TRACKING_TOKEN_NOT_FOUND")
    return ticket


async def get_public_ticket_status(db: AsyncSession, raw_token: str) -> PublicTicketStatusResponse:
    ticket = await _find_ticket_by_tracking_token(db, raw_token)
    store = await db.get(Store, ticket.store_id)
    if store is None:
        raise NotFoundError("Store not found")
    business = await db.get(Business, store.business_id)
    settings_row = await db.scalar(select(StoreSettings).where(StoreSettings.store_id == store.id))

    if ticket.status == QueueStatus.WAITING:
        est = await calculate_wait_estimate(
            db,
            store_id=store.id,
            party_size=ticket.party_size,
            reference_joined_at=ticket.joined_at,
            exclude_ticket_id=ticket.id,
        )
        groups_ahead = est.groups_ahead
        people_ahead = est.people_ahead
        est_wait = est.estimated_wait_minutes
        basis = est.basis
    else:
        groups_ahead = 0
        people_ahead = 0
        est_wait = 0
        basis = "ticket_not_waiting"

    assigned_row = (
        await db.execute(
            select(RestaurantTable.table_number, RestaurantTable.zone)
            .join(TableAssignment, TableAssignment.table_id == RestaurantTable.id)
            .where(
                TableAssignment.queue_ticket_id == ticket.id,
                TableAssignment.status == TableAssignmentStatus.ACTIVE,
            )
            .limit(1)
        )
    ).first()

    push_link = await db.scalar(
        select(TicketPushSubscription)
        .join(PushSubscription, PushSubscription.id == TicketPushSubscription.push_subscription_id)
        .where(
            TicketPushSubscription.queue_ticket_id == ticket.id,
            PushSubscription.is_active.is_(True),
        )
        .limit(1)
    )

    app_cfg = get_settings()
    return PublicTicketStatusResponse(
        queue_number=ticket.queue_number,
        status=ticket.status,
        party_size=ticket.party_size,
        customer_name=ticket.customer_name,
        customer_acknowledged=ticket.customer_acknowledged,
        groups_ahead=groups_ahead,
        people_ahead=people_ahead,
        estimated_wait_minutes=est_wait,
        estimate_basis=basis,
        assigned_table_number=assigned_row[0] if assigned_row else None,
        assigned_table_zone=assigned_row[1] if assigned_row else None,
        store_name=store.name,
        store_address=store.address,
        store_city=store.city,
        business_name=business.name if business else store.name,
        brand_color=business.brand_color if business else "#2563eb",
        logo_text=business.logo_text if business else "QM",
        allow_customer_cancellation=settings_row.allow_customer_cancellation
        if settings_row
        else True,
        show_estimated_wait=settings_row.show_estimated_wait if settings_row else True,
        show_groups_ahead=settings_row.show_groups_ahead if settings_row else True,
        welcome_message=settings_row.welcome_message if settings_row else "Welcome!",
        ready_message=settings_row.ready_message if settings_row else "Your table is ready!",
        push_subscribed=push_link is not None,
        sound_enabled=push_link.sound_enabled
        if push_link
        else (settings_row.sound_enabled if settings_row else True),
        vapid_public_key=app_cfg.VAPID_PUBLIC_KEY,
        joined_at=ticket.joined_at,
        notified_at=ticket.notified_at,
        seated_at=ticket.seated_at,
        cancelled_at=ticket.cancelled_at,
        expired_at=ticket.expired_at,
    )


async def get_public_ticket_events(
    db: AsyncSession, raw_token: str
) -> list[PublicQueueEventResponse]:
    ticket = await _find_ticket_by_tracking_token(db, raw_token)
    events = list(
        await db.scalars(
            select(QueueEvent)
            .where(QueueEvent.queue_ticket_id == ticket.id)
            .order_by(QueueEvent.created_at.asc())
        )
    )
    return [
        PublicQueueEventResponse(
            event_type=e.event_type,
            previous_status=e.previous_status,
            new_status=e.new_status,
            created_at=e.created_at,
        )
        for e in events
    ]


async def cancel_ticket_by_customer(db: AsyncSession, raw_token: str) -> PublicTicketStatusResponse:
    ticket = await _find_ticket_by_tracking_token(db, raw_token, for_update=True)
    settings_row = await db.scalar(
        select(StoreSettings).where(StoreSettings.store_id == ticket.store_id)
    )
    if settings_row is not None and not settings_row.allow_customer_cancellation:
        raise ForbiddenError(
            "This store does not allow self-service ticket cancellation. Please notify the host desk."
        )

    validate_queue_transition(ticket.status, QueueStatus.CANCELLED)

    prev_status = ticket.status
    now = utc_now()
    await _release_ticket_active_tables(db, ticket.id)
    ticket.status = QueueStatus.CANCELLED
    ticket.cancelled_at = now
    ticket.estimated_wait_minutes = 0

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.CANCELLED,
            previous_status=prev_status,
            new_status=QueueStatus.CANCELLED,
            performed_by=None,
            actor_name=ticket.customer_name or "Customer",
            actor_role=UserRole.CUSTOMER.value,
            metadata_json={"cancelled_by": "customer"},
        )
    )
    await db.commit()
    await db.refresh(ticket)

    hydrated = (await _hydrate_tickets(db, [ticket]))[0]
    await ws_manager.publish_store_event(
        str(ticket.store_id), "queue.customer_cancelled", hydrated.model_dump(mode="json")
    )
    await ws_manager.publish_customer_event(
        ticket.tracking_token_hash,
        "queue.cancelled",
        {"queue_number": ticket.queue_number, "status": QueueStatus.CANCELLED.value},
    )
    await _broadcast_waiting_positions(db, ticket.store_id)
    return await get_public_ticket_status(db, raw_token)


async def acknowledge_ticket_by_customer(
    db: AsyncSession, raw_token: str
) -> PublicTicketStatusResponse:
    ticket = await _find_ticket_by_tracking_token(db, raw_token, for_update=True)
    if ticket.status != QueueStatus.NOTIFIED:
        raise BadRequestError(
            "Only NOTIFIED tickets can be acknowledged.", code="TICKET_NOT_NOTIFIED"
        )

    ticket.customer_acknowledged = True
    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=QueueEventType.ACKNOWLEDGED,
            previous_status=ticket.status,
            new_status=ticket.status,
            performed_by=None,
            actor_name=ticket.customer_name or "Customer",
            actor_role=UserRole.CUSTOMER.value,
            metadata_json={"acknowledged": True},
        )
    )
    await db.commit()

    await ws_manager.publish_store_event(
        str(ticket.store_id),
        "queue.customer_acknowledged",
        {"ticket_id": str(ticket.id), "queue_number": ticket.queue_number, "acknowledged": True},
    )
    return await get_public_ticket_status(db, raw_token)


async def register_ticket_push_subscription(
    db: AsyncSession,
    raw_token: str,
    payload: RegisterPushSubscriptionRequest,
    user_agent: str | None,
) -> PushSubscriptionStatusResponse:
    ticket = await _find_ticket_by_tracking_token(db, raw_token)
    if ticket.status in TERMINAL_STATUSES:
        raise BadRequestError("Cannot register push alerts for a completed or cancelled ticket.")

    endpoint = payload.endpoint.strip()
    sub = await db.scalar(select(PushSubscription).where(PushSubscription.endpoint == endpoint))
    if sub is None:
        sub = PushSubscription(
            endpoint=endpoint,
            p256dh=payload.keys.p256dh,
            auth=payload.keys.auth,
            expiration_time=payload.expiration_time,
            user_agent=user_agent,
            is_active=True,
        )
        db.add(sub)
        await db.flush()
    else:
        sub.p256dh = payload.keys.p256dh
        sub.auth = payload.keys.auth
        sub.expiration_time = payload.expiration_time
        sub.user_agent = user_agent or sub.user_agent
        sub.is_active = True

    link = await db.scalar(
        select(TicketPushSubscription).where(
            TicketPushSubscription.queue_ticket_id == ticket.id,
            TicketPushSubscription.push_subscription_id == sub.id,
        )
    )
    if link is None:
        db.add(
            TicketPushSubscription(
                queue_ticket_id=ticket.id,
                push_subscription_id=sub.id,
                sound_enabled=payload.sound_enabled,
            )
        )
    else:
        link.sound_enabled = payload.sound_enabled

    await db.commit()
    preview = endpoint[:40] + "..." if len(endpoint) > 40 else endpoint
    return PushSubscriptionStatusResponse(
        subscribed=True, sound_enabled=payload.sound_enabled, endpoint_preview=preview
    )


async def remove_ticket_push_subscription(
    db: AsyncSession,
    raw_token: str,
    endpoint: str | None = None,
) -> PushSubscriptionStatusResponse:
    ticket = await _find_ticket_by_tracking_token(db, raw_token)
    if endpoint:
        sub = await db.scalar(
            select(PushSubscription).where(PushSubscription.endpoint == endpoint.strip())
        )
        if sub is not None:
            await db.execute(
                delete(TicketPushSubscription).where(
                    TicketPushSubscription.queue_ticket_id == ticket.id,
                    TicketPushSubscription.push_subscription_id == sub.id,
                )
            )
    else:
        await db.execute(
            delete(TicketPushSubscription).where(
                TicketPushSubscription.queue_ticket_id == ticket.id
            )
        )
    await db.commit()
    return PushSubscriptionStatusResponse(
        subscribed=False, sound_enabled=False, endpoint_preview=None
    )
