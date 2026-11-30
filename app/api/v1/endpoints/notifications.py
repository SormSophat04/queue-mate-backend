from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.core.permissions import Permission
from app.db.dependencies import get_current_user, verify_store_access
from app.db.session import get_db
from app.models.enums import NotificationDeliveryStatus, NotificationType
from app.models.notification import Notification
from app.models.queue import QueueTicket
from app.models.user import User
from app.schemas.common import APIResponse, make_pagination_meta, ok
from app.schemas.queue import NotificationResponse

router = APIRouter(tags=["Notifications"])


@router.get(
    "/stores/{store_id}/notifications", response_model=APIResponse[list[NotificationResponse]]
)
async def list_store_notifications(
    store_id: uuid.UUID,
    notification_type: NotificationType | None = Query(default=None),
    delivery_status: NotificationDeliveryStatus | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_store_access(db, current_user, store_id, Permission.NOTIFICATION_READ)

    stmt = (
        select(Notification, QueueTicket.queue_number, QueueTicket.customer_name)
        .join(QueueTicket, QueueTicket.id == Notification.queue_ticket_id)
        .where(Notification.store_id == store_id)
    )
    count_stmt = select(func.count(Notification.id)).where(Notification.store_id == store_id)

    if notification_type is not None:
        stmt = stmt.where(Notification.notification_type == notification_type)
        count_stmt = count_stmt.where(Notification.notification_type == notification_type)
    if delivery_status is not None:
        stmt = stmt.where(Notification.delivery_status == delivery_status)
        count_stmt = count_stmt.where(Notification.delivery_status == delivery_status)

    total = await db.scalar(count_stmt) or 0
    rows = (
        await db.execute(
            stmt.order_by(Notification.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    items: list[dict] = []
    for ntf, queue_number, customer_name in rows:
        item = NotificationResponse.model_validate(ntf)
        item.queue_number = queue_number
        item.customer_name = customer_name
        items.append(item.model_dump(mode="json"))

    return ok(
        items,
        message="Store notifications retrieved",
        meta=make_pagination_meta(page, page_size, int(total)),
    )


@router.get("/notifications/{notification_id}", response_model=APIResponse[NotificationResponse])
async def get_notification(
    notification_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(Notification, QueueTicket.queue_number, QueueTicket.customer_name)
            .join(QueueTicket, QueueTicket.id == Notification.queue_ticket_id)
            .where(Notification.id == notification_id)
        )
    ).first()
    if row is None:
        raise NotFoundError("Notification not found", code="NOTIFICATION_NOT_FOUND")
    ntf, queue_number, customer_name = row
    await verify_store_access(db, current_user, ntf.store_id, Permission.NOTIFICATION_READ)

    item = NotificationResponse.model_validate(ntf)
    item.queue_number = queue_number
    item.customer_name = customer_name
    return ok(item.model_dump(mode="json"), message="Notification retrieved")
