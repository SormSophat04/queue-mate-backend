from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import enforce_public_rate_limit
from app.db.session import get_db
from app.schemas.common import APIResponse, ok
from app.schemas.queue import (
    PublicQueueEventResponse,
    PublicTicketStatusResponse,
    PushSubscriptionStatusResponse,
    RegisterPushSubscriptionRequest,
    RemovePushSubscriptionRequest,
)
from app.services import queue_service

router = APIRouter(prefix="/public/queue", tags=["Customer Tracking"])


@router.get("/{tracking_token}", response_model=APIResponse[PublicTicketStatusResponse])
async def get_customer_ticket(
    tracking_token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    await enforce_public_rate_limit(request, bucket="public-track")
    status_data = await queue_service.get_public_ticket_status(db, tracking_token)
    return ok(status_data.model_dump(mode="json"), message="Queue status retrieved")


@router.get("/{tracking_token}/events", response_model=APIResponse[list[PublicQueueEventResponse]])
async def get_customer_ticket_events(
    tracking_token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    await enforce_public_rate_limit(request, bucket="public-track")
    events = await queue_service.get_public_ticket_events(db, tracking_token)
    return ok(
        [e.model_dump(mode="json") for e in events], message="Queue activity timeline retrieved"
    )


@router.post("/{tracking_token}/cancel", response_model=APIResponse[PublicTicketStatusResponse])
async def cancel_customer_ticket(
    tracking_token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    await enforce_public_rate_limit(request, bucket="public-track-mutate", limit=20)
    status_data = await queue_service.cancel_ticket_by_customer(db, tracking_token)
    return ok(status_data.model_dump(mode="json"), message="Your queue ticket has been cancelled")


@router.post(
    "/{tracking_token}/acknowledge", response_model=APIResponse[PublicTicketStatusResponse]
)
async def acknowledge_table_ready(
    tracking_token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    await enforce_public_rate_limit(request, bucket="public-track-mutate", limit=30)
    status_data = await queue_service.acknowledge_ticket_by_customer(db, tracking_token)
    return ok(status_data.model_dump(mode="json"), message="Table-ready notification acknowledged")


@router.post(
    "/{tracking_token}/push-subscription",
    response_model=APIResponse[PushSubscriptionStatusResponse],
)
async def register_push_subscription(
    tracking_token: str,
    payload: RegisterPushSubscriptionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    await enforce_public_rate_limit(request, bucket="public-push", limit=30)
    res = await queue_service.register_ticket_push_subscription(
        db,
        tracking_token,
        payload,
        user_agent=request.headers.get("user-agent"),
    )
    return ok(res.model_dump(mode="json"), message="Push notification subscription registered")


@router.delete(
    "/{tracking_token}/push-subscription",
    response_model=APIResponse[PushSubscriptionStatusResponse],
)
async def remove_push_subscription(
    tracking_token: str,
    request: Request,
    payload: RemovePushSubscriptionRequest | None = None,
    db: AsyncSession = Depends(get_db),
):
    await enforce_public_rate_limit(request, bucket="public-push", limit=30)
    res = await queue_service.remove_ticket_push_subscription(
        db,
        tracking_token,
        endpoint=payload.endpoint if payload else None,
    )
    return ok(res.model_dump(mode="json"), message="Push notification subscription removed")
