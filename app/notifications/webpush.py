from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

from pywebpush import WebPushException, webpush
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.enums import NotificationDeliveryStatus
from app.models.notification import Notification, PushSubscription, TicketPushSubscription
from app.utils.time import utc_now

logger = logging.getLogger("queuemate.webpush")


def _send_webpush_sync(
    subscription_info: dict[str, Any],
    payload_str: str,
    vapid_private_key: str,
    vapid_subject: str,
) -> None:
    webpush(
        subscription_info=subscription_info,
        data=payload_str,
        vapid_private_key=vapid_private_key,
        vapid_claims={"sub": vapid_subject},
        ttl=300,
    )


async def deliver_notification_in_session(
    db: AsyncSession,
    notification_id: uuid.UUID,
    push_payload: dict[str, Any],
) -> None:
    """Send Web Push to all active subscriptions linked to the notification's queue ticket."""
    settings = get_settings()
    notification = await db.get(Notification, notification_id)
    if notification is None:
        return

    rows = (
        await db.execute(
            select(TicketPushSubscription, PushSubscription)
            .join(
                PushSubscription, PushSubscription.id == TicketPushSubscription.push_subscription_id
            )
            .where(
                TicketPushSubscription.queue_ticket_id == notification.queue_ticket_id,
                PushSubscription.is_active.is_(True),
            )
        )
    ).all()

    if not rows:
        notification.delivery_status = NotificationDeliveryStatus.SENT
        notification.sent_at = utc_now()
        notification.error_message = "No active Web Push subscription registered for ticket"
        await db.commit()
        return

    if not settings.vapid_configured:
        notification.delivery_status = NotificationDeliveryStatus.FAILED
        notification.error_message = "VAPID credentials are not configured on the server"
        await db.commit()
        return

    payload_str = json.dumps(push_payload, default=str)
    delivered_any = False
    errors: list[str] = []

    for link, sub in rows:
        sub_info = {
            "endpoint": sub.endpoint,
            "keys": {
                "p256dh": sub.p256dh,
                "auth": sub.auth,
            },
        }
        try:
            await asyncio.to_thread(
                _send_webpush_sync,
                sub_info,
                payload_str,
                settings.VAPID_PRIVATE_KEY or "",
                settings.VAPID_SUBJECT,
            )
            delivered_any = True
        except WebPushException as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            errors.append(f"HTTP {status_code or 'error'}: {exc}")
            logger.warning(
                "Web Push delivery failed",
                extra={
                    "context": {"notification_id": str(notification_id), "status_code": status_code}
                },
            )
            if status_code in (404, 410):
                # Subscription expired or unsubscribed by browser — deactivate & unlink
                sub.is_active = False
                await db.execute(
                    delete(TicketPushSubscription).where(TicketPushSubscription.id == link.id)
                )
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            logger.warning(
                "Unexpected Web Push delivery error",
                extra={
                    "context": {
                        "notification_id": str(notification_id),
                        "error": type(exc).__name__,
                    }
                },
            )

    notification.sent_at = utc_now()
    if delivered_any:
        notification.delivery_status = NotificationDeliveryStatus.DELIVERED
        notification.error_message = "; ".join(errors) if errors else None
    else:
        notification.delivery_status = NotificationDeliveryStatus.FAILED
        notification.error_message = "; ".join(errors) or "Push delivery failed"

    await db.commit()


def schedule_push_delivery(
    notification_id: uuid.UUID,
    push_payload: dict[str, Any],
) -> None:
    """Fire-and-forget async Web Push dispatch using an isolated DB session."""

    async def _runner() -> None:
        try:
            session_factory = get_session_factory()
            async with session_factory() as session:
                await deliver_notification_in_session(session, notification_id, push_payload)
        except Exception as exc:
            logger.error(
                "Background push delivery task crashed",
                extra={
                    "context": {
                        "notification_id": str(notification_id),
                        "error": type(exc).__name__,
                    }
                },
            )

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_runner())
    except RuntimeError:
        logger.debug("No running event loop for push dispatch")
