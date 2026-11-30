from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.core.permissions import Permission
from app.db.dependencies import RequestContext, verify_store_access
from app.models.enums import (
    NotificationChannel,
    NotificationDeliveryStatus,
    NotificationType,
    QueueEventType,
    QueueStatus,
    TableAssignmentStatus,
    TableStatus,
)
from app.models.notification import Notification
from app.models.queue import QueueEvent, QueueTicket
from app.models.store import StoreSettings
from app.models.table import RestaurantTable, TableAssignment
from app.models.user import User
from app.notifications.webpush import schedule_push_delivery
from app.schemas.table import (
    ActiveAssignmentSummary,
    TableAssignRequest,
    TableCreate,
    TableResponse,
    TableUpdate,
)
from app.services.audit_service import record_audit_log
from app.utils.time import utc_now
from app.websocket.manager import ws_manager


async def _hydrate_tables(db: AsyncSession, tables: list[RestaurantTable]) -> list[TableResponse]:
    if not tables:
        return []
    table_ids = [t.id for t in tables]
    active_rows = (
        await db.execute(
            select(TableAssignment, QueueTicket)
            .join(QueueTicket, QueueTicket.id == TableAssignment.queue_ticket_id)
            .where(
                TableAssignment.table_id.in_(table_ids),
                TableAssignment.status == TableAssignmentStatus.ACTIVE,
            )
        )
    ).all()

    by_table: dict[uuid.UUID, ActiveAssignmentSummary] = {}
    for ta, ticket in active_rows:
        by_table[ta.table_id] = ActiveAssignmentSummary(
            assignment_id=ta.id,
            queue_ticket_id=ticket.id,
            queue_number=ticket.queue_number,
            customer_name=ticket.customer_name,
            party_size=ticket.party_size,
            assigned_at=ta.assigned_at,
        )

    out: list[TableResponse] = []
    for tbl in tables:
        resp = TableResponse.model_validate(tbl)
        summary = by_table.get(tbl.id)
        if summary:
            resp.current_ticket_id = summary.queue_ticket_id
            resp.active_assignment = summary
        out.append(resp)
    return out


async def list_store_tables(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    *,
    status_filter: TableStatus | None = None,
    available_only: bool = False,
    min_capacity: int | None = None,
) -> list[TableResponse]:
    await verify_store_access(db, user, store_id, Permission.TABLE_READ)
    stmt = select(RestaurantTable).where(RestaurantTable.store_id == store_id)
    if available_only:
        stmt = stmt.where(RestaurantTable.status == TableStatus.AVAILABLE)
    elif status_filter is not None:
        stmt = stmt.where(RestaurantTable.status == status_filter)
    if min_capacity is not None:
        stmt = stmt.where(RestaurantTable.capacity >= min_capacity)
    tables = list(await db.scalars(stmt.order_by(RestaurantTable.table_number.asc())))
    return await _hydrate_tables(db, tables)


async def create_table(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    payload: TableCreate,
    ctx: RequestContext,
) -> TableResponse:
    access = await verify_store_access(db, user, store_id, Permission.TABLE_WRITE)
    normalized_num = payload.table_number.strip()
    dup = await db.scalar(
        select(RestaurantTable.id).where(
            RestaurantTable.store_id == store_id,
            func.lower(RestaurantTable.table_number) == normalized_num.lower(),
        )
    )
    if dup is not None:
        raise ConflictError(
            f"Table '{normalized_num}' already exists in this store.", code="DUPLICATE_TABLE_NUMBER"
        )

    table = RestaurantTable(
        store_id=store_id,
        table_number=normalized_num,
        capacity=payload.capacity,
        zone=payload.zone.strip(),
        status=payload.status,
        description=payload.description,
    )
    db.add(table)
    await db.flush()
    await record_audit_log(
        db,
        action="TABLE_CREATED",
        resource_type="RestaurantTable",
        resource_id=table.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=store_id,
        metadata={"table_number": table.table_number, "capacity": table.capacity},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(table)
    hydrated = (await _hydrate_tables(db, [table]))[0]
    await ws_manager.publish_store_event(
        str(store_id), "table.created", hydrated.model_dump(mode="json")
    )
    return hydrated


async def get_table(db: AsyncSession, user: User, table_id: uuid.UUID) -> TableResponse:
    table = await db.get(RestaurantTable, table_id)
    if table is None:
        raise NotFoundError("Table not found", code="TABLE_NOT_FOUND")
    await verify_store_access(db, user, table.store_id, Permission.TABLE_READ)
    return (await _hydrate_tables(db, [table]))[0]


async def update_table(
    db: AsyncSession,
    user: User,
    table_id: uuid.UUID,
    payload: TableUpdate,
    ctx: RequestContext,
) -> TableResponse:
    table = await db.scalar(
        select(RestaurantTable).where(RestaurantTable.id == table_id).with_for_update()
    )
    if table is None:
        raise NotFoundError("Table not found", code="TABLE_NOT_FOUND")
    access = await verify_store_access(db, user, table.store_id, Permission.TABLE_WRITE)

    update_data = payload.model_dump(exclude_unset=True)
    if "table_number" in update_data and update_data["table_number"] is not None:
        normalized_num = update_data["table_number"].strip()
        dup = await db.scalar(
            select(RestaurantTable.id).where(
                RestaurantTable.store_id == table.store_id,
                RestaurantTable.id != table.id,
                func.lower(RestaurantTable.table_number) == normalized_num.lower(),
            )
        )
        if dup is not None:
            raise ConflictError(
                f"Table '{normalized_num}' already exists in this store.",
                code="DUPLICATE_TABLE_NUMBER",
            )
        update_data["table_number"] = normalized_num

    if "status" in update_data and update_data["status"] in (
        TableStatus.AVAILABLE,
        TableStatus.INACTIVE,
    ):
        active_ta = await db.scalar(
            select(TableAssignment)
            .where(
                TableAssignment.table_id == table.id,
                TableAssignment.status == TableAssignmentStatus.ACTIVE,
            )
            .with_for_update()
        )
        if active_ta is not None:
            active_ta.status = TableAssignmentStatus.RELEASED
            active_ta.released_at = utc_now()

    for field, value in update_data.items():
        setattr(table, field, value)

    await record_audit_log(
        db,
        action="TABLE_UPDATED",
        resource_type="RestaurantTable",
        resource_id=table.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=table.store_id,
        metadata={"updated_fields": sorted(update_data.keys())},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(table)
    hydrated = (await _hydrate_tables(db, [table]))[0]
    await ws_manager.publish_store_event(
        str(table.store_id), "table.updated", hydrated.model_dump(mode="json")
    )
    return hydrated


async def delete_table(
    db: AsyncSession,
    user: User,
    table_id: uuid.UUID,
    ctx: RequestContext,
) -> None:
    table = await db.scalar(
        select(RestaurantTable).where(RestaurantTable.id == table_id).with_for_update()
    )
    if table is None:
        raise NotFoundError("Table not found", code="TABLE_NOT_FOUND")
    access = await verify_store_access(db, user, table.store_id, Permission.TABLE_WRITE)

    active_ta = await db.scalar(
        select(TableAssignment.id).where(
            TableAssignment.table_id == table.id,
            TableAssignment.status == TableAssignmentStatus.ACTIVE,
        )
    )
    if active_ta is not None or table.status in (
        TableStatus.OCCUPIED,
        TableStatus.RESERVED_FOR_QUEUE,
    ):
        raise ConflictError(
            "Release the active assignment on this table before deleting it.",
            code="TABLE_IN_USE",
        )

    store_id = table.store_id
    table_number = table.table_number
    await db.delete(table)
    await record_audit_log(
        db,
        action="TABLE_DELETED",
        resource_type="RestaurantTable",
        resource_id=table_id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=store_id,
        metadata={"table_number": table_number},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await ws_manager.publish_store_event(
        str(store_id), "table.updated", {"id": str(table_id), "deleted": True}
    )


async def assign_table(
    db: AsyncSession,
    user: User,
    table_id: uuid.UUID,
    payload: TableAssignRequest,
    ctx: RequestContext,
) -> TableResponse:
    # Acquire row-level locks on table and ticket to eliminate concurrent double-assignment races
    table = await db.scalar(
        select(RestaurantTable).where(RestaurantTable.id == table_id).with_for_update()
    )
    if table is None:
        raise NotFoundError("Table not found", code="TABLE_NOT_FOUND")
    access = await verify_store_access(db, user, table.store_id, Permission.TABLE_ASSIGN)

    ticket = await db.scalar(
        select(QueueTicket).where(QueueTicket.id == payload.queue_ticket_id).with_for_update()
    )
    if ticket is None or ticket.store_id != table.store_id:
        raise NotFoundError("Queue ticket not found in this store", code="TICKET_NOT_FOUND")

    if table.status == TableStatus.INACTIVE:
        raise BadRequestError(
            f"Table '{table.table_number}' is inactive and cannot be assigned.",
            code="TABLE_INACTIVE",
        )

    if table.capacity < ticket.party_size:
        raise BadRequestError(
            f"Table '{table.table_number}' capacity ({table.capacity}) is insufficient for party size {ticket.party_size}.",
            code="INSUFFICIENT_TABLE_CAPACITY",
            details={"table_capacity": table.capacity, "party_size": ticket.party_size},
        )

    if ticket.status not in (QueueStatus.WAITING, QueueStatus.NOTIFIED):
        raise ConflictError(
            f"Cannot assign a table to a ticket in '{ticket.status.value}' status.",
            code="INVALID_TICKET_STATUS",
        )

    existing_table_assignment = await db.scalar(
        select(TableAssignment)
        .where(
            TableAssignment.table_id == table.id,
            TableAssignment.status == TableAssignmentStatus.ACTIVE,
        )
        .with_for_update()
    )
    if (
        existing_table_assignment is not None
        and existing_table_assignment.queue_ticket_id != ticket.id
    ):
        raise ConflictError(
            f"Table '{table.table_number}' already has an active assignment.",
            code="TABLE_ALREADY_ASSIGNED",
        )
    if table.status == TableStatus.OCCUPIED and (
        existing_table_assignment is None or existing_table_assignment.queue_ticket_id != ticket.id
    ):
        raise ConflictError(
            f"Table '{table.table_number}' is currently occupied.", code="TABLE_OCCUPIED"
        )

    existing_ticket_assignment = await db.scalar(
        select(TableAssignment)
        .where(
            TableAssignment.queue_ticket_id == ticket.id,
            TableAssignment.status == TableAssignmentStatus.ACTIVE,
        )
        .with_for_update()
    )
    if existing_ticket_assignment is not None and existing_ticket_assignment.table_id != table.id:
        raise ConflictError(
            f"Ticket '{ticket.queue_number}' is already assigned to another active table.",
            code="TICKET_ALREADY_ASSIGNED",
        )

    now = utc_now()
    prev_status = ticket.status
    reserve_notification: Notification | None = None
    reserve_ready_msg: str | None = None
    reserve_settings: StoreSettings | None = None

    if payload.mode == "SEAT":
        table.status = TableStatus.OCCUPIED
        ticket.status = QueueStatus.SEATED
        ticket.seated_at = now
        ticket.notified_at = ticket.notified_at or now
        ticket.customer_acknowledged = True
        ticket.estimated_wait_minutes = 0
        event_type = QueueEventType.SEATED
    else:
        table.status = TableStatus.RESERVED_FOR_QUEUE
        ticket.status = QueueStatus.NOTIFIED
        ticket.notified_at = now
        ticket.notification_attempts += 1
        ticket.customer_acknowledged = False
        ticket.estimated_wait_minutes = 0
        event_type = QueueEventType.TABLE_ASSIGNED

        reserve_settings = await db.scalar(
            select(StoreSettings).where(StoreSettings.store_id == table.store_id)
        )
        reserve_ready_msg = (
            reserve_settings.ready_message
            if reserve_settings
            else f"Table {table.table_number} is ready—please check in with the host desk."
        )
        reserve_notification = Notification(
            store_id=table.store_id,
            queue_ticket_id=ticket.id,
            notification_type=NotificationType.TABLE_READY,
            channel=NotificationChannel.WEB_PUSH,
            title=f"Table Ready — {ticket.queue_number} at {access.store.name}",
            body=reserve_ready_msg,
            delivery_status=NotificationDeliveryStatus.PENDING,
        )
        db.add(reserve_notification)
        await db.flush()

    if existing_table_assignment is None:
        db.add(
            TableAssignment(
                table_id=table.id,
                queue_ticket_id=ticket.id,
                assigned_by=user.id,
                assigned_at=now,
                status=TableAssignmentStatus.ACTIVE,
            )
        )

    db.add(
        QueueEvent(
            queue_ticket_id=ticket.id,
            event_type=event_type,
            previous_status=prev_status,
            new_status=ticket.status,
            performed_by=user.id,
            actor_name=user.full_name,
            actor_role=access.role.value,
            metadata_json={
                "table_id": str(table.id),
                "table_number": table.table_number,
                "mode": payload.mode,
            },
        )
    )
    await record_audit_log(
        db,
        action="TABLE_ASSIGNED",
        resource_type="RestaurantTable",
        resource_id=table.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=table.store_id,
        metadata={
            "ticket_id": str(ticket.id),
            "queue_number": ticket.queue_number,
            "mode": payload.mode,
        },
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError(
            "Table or ticket was concurrently assigned by another request.",
            code="CONCURRENT_TABLE_ASSIGNMENT",
        ) from exc

    await db.refresh(table)
    hydrated = (await _hydrate_tables(db, [table]))[0]
    await ws_manager.publish_store_event(
        str(table.store_id), "table.assigned", hydrated.model_dump(mode="json")
    )
    if payload.mode == "RESERVE":
        await ws_manager.publish_customer_event(
            ticket.tracking_token_hash,
            "queue.table_ready",
            {
                "queue_number": ticket.queue_number,
                "status": ticket.status.value,
                "store_name": access.store.name,
                "table_number": table.table_number,
                "message": reserve_ready_msg,
                "notified_at": now.isoformat(),
                "tag": f"queuemate-ready-{ticket.queue_number}",
            },
        )
        if reserve_notification is not None and (
            reserve_settings is None or reserve_settings.notification_enabled
        ):
            app_cfg = get_settings()
            schedule_push_delivery(
                reserve_notification.id,
                {
                    "type": NotificationType.TABLE_READY.value,
                    "title": reserve_notification.title,
                    "body": reserve_notification.body,
                    "queue_number": ticket.queue_number,
                    "store_name": access.store.name,
                    "table_number": table.table_number,
                    "notified_at": now.isoformat(),
                    "tag": f"queuemate-ready-{ticket.queue_number}",
                    "url": f"{app_cfg.FRONTEND_URL}/queue",
                },
            )
    else:
        await ws_manager.publish_customer_event(
            ticket.tracking_token_hash,
            "queue.status_changed",
            {
                "queue_number": ticket.queue_number,
                "status": ticket.status.value,
                "table_number": table.table_number,
            },
        )
    return hydrated


async def release_table(
    db: AsyncSession,
    user: User,
    table_id: uuid.UUID,
    ctx: RequestContext,
) -> TableResponse:
    table = await db.scalar(
        select(RestaurantTable).where(RestaurantTable.id == table_id).with_for_update()
    )
    if table is None:
        raise NotFoundError("Table not found", code="TABLE_NOT_FOUND")
    access = await verify_store_access(db, user, table.store_id, Permission.TABLE_ASSIGN)

    now = utc_now()
    active_ta = await db.scalar(
        select(TableAssignment)
        .where(
            TableAssignment.table_id == table.id,
            TableAssignment.status == TableAssignmentStatus.ACTIVE,
        )
        .with_for_update()
    )
    if active_ta is not None:
        active_ta.status = TableAssignmentStatus.RELEASED
        active_ta.released_at = now

    if table.status != TableStatus.INACTIVE:
        table.status = TableStatus.AVAILABLE

    await record_audit_log(
        db,
        action="TABLE_RELEASED",
        resource_type="RestaurantTable",
        resource_id=table.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=table.store_id,
        metadata={"released_assignment_id": str(active_ta.id) if active_ta else None},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(table)
    hydrated = (await _hydrate_tables(db, [table]))[0]
    await ws_manager.publish_store_event(
        str(table.store_id), "table.released", hydrated.model_dump(mode="json")
    )
    return hydrated
