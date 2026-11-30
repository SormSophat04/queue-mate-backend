from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import enforce_public_rate_limit
from app.db.dependencies import (
    RequestContext,
    bearer_scheme,
    get_current_user,
    get_request_context,
)
from app.db.session import get_db
from app.models.enums import QueueStatus
from app.models.user import User
from app.schemas.common import APIResponse, make_pagination_meta, ok
from app.schemas.queue import (
    NotifyTicketRequest,
    QueueEventResponse,
    QueueJoinRequest,
    QueueJoinResponse,
    QueueTicketResponse,
    SeatTicketRequest,
    StoreQueueListResponse,
    TicketActionReasonRequest,
)
from app.services import queue_service

router = APIRouter(tags=["Queue Management"])


async def _optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User | None:
    if credentials is None:
        return None
    return await get_current_user(credentials, db)


@router.post(
    "/queues/join",
    response_model=APIResponse[QueueJoinResponse],
    status_code=status.HTTP_201_CREATED,
)
async def join_queue(
    payload: QueueJoinRequest,
    request: Request,
    staff_user: User | None = Depends(_optional_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    if payload.qr_token:
        await enforce_public_rate_limit(request, bucket="public-queue-join")
    result = await queue_service.join_queue(db, payload, staff_user=staff_user, ctx=ctx)
    return ok(result.model_dump(mode="json"), message="Successfully joined the queue")


@router.get("/stores/{store_id}/queue", response_model=APIResponse[StoreQueueListResponse])
async def get_store_queue(
    store_id: uuid.UUID,
    status_filter: QueueStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
    min_party_size: int | None = Query(default=None, ge=1),
    max_party_size: int | None = Query(default=None, ge=1),
    queue_date: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    data, total = await queue_service.list_store_queue(
        db,
        current_user,
        store_id,
        status_filter=status_filter,
        search=search,
        min_party_size=min_party_size,
        max_party_size=max_party_size,
        queue_date=queue_date,
        page=page,
        page_size=page_size,
    )
    return ok(
        data.model_dump(mode="json"),
        message="Store queue retrieved",
        meta=make_pagination_meta(page, page_size, total),
    )


@router.get("/queues/{ticket_id}", response_model=APIResponse[QueueTicketResponse])
async def get_ticket(
    ticket_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    ticket = await queue_service.get_ticket(db, current_user, ticket_id)
    return ok(ticket.model_dump(mode="json"), message="Queue ticket retrieved")


@router.post("/queues/{ticket_id}/notify", response_model=APIResponse[QueueTicketResponse])
async def notify_ticket(
    ticket_id: uuid.UUID,
    payload: NotifyTicketRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    ticket = await queue_service.notify_ticket(
        db, current_user, ticket_id, payload or NotifyTicketRequest(), ctx
    )
    return ok(ticket.model_dump(mode="json"), message="Customer notified")


@router.post("/queues/{ticket_id}/recall", response_model=APIResponse[QueueTicketResponse])
async def recall_ticket(
    ticket_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    ticket = await queue_service.recall_ticket(db, current_user, ticket_id, ctx)
    return ok(ticket.model_dump(mode="json"), message="Customer recalled")


@router.post("/queues/{ticket_id}/requeue", response_model=APIResponse[QueueTicketResponse])
async def requeue_ticket(
    ticket_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    ticket = await queue_service.requeue_ticket(db, current_user, ticket_id, ctx)
    return ok(ticket.model_dump(mode="json"), message="Ticket returned to waiting queue")


@router.post("/queues/{ticket_id}/seat", response_model=APIResponse[QueueTicketResponse])
async def seat_ticket(
    ticket_id: uuid.UUID,
    payload: SeatTicketRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    ticket = await queue_service.seat_ticket(
        db, current_user, ticket_id, payload or SeatTicketRequest(), ctx
    )
    return ok(ticket.model_dump(mode="json"), message="Customer marked as seated")


@router.post("/queues/{ticket_id}/skip", response_model=APIResponse[QueueTicketResponse])
async def skip_ticket(
    ticket_id: uuid.UUID,
    payload: TicketActionReasonRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    ticket = await queue_service.skip_ticket(
        db, current_user, ticket_id, payload.reason if payload else None, ctx
    )
    return ok(ticket.model_dump(mode="json"), message="Queue ticket skipped")


@router.post("/queues/{ticket_id}/cancel", response_model=APIResponse[QueueTicketResponse])
async def cancel_ticket(
    ticket_id: uuid.UUID,
    payload: TicketActionReasonRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    ticket = await queue_service.cancel_ticket_by_staff(
        db, current_user, ticket_id, payload.reason if payload else None, ctx
    )
    return ok(ticket.model_dump(mode="json"), message="Queue ticket cancelled")


@router.get("/queues/{ticket_id}/events", response_model=APIResponse[list[QueueEventResponse]])
async def get_ticket_events(
    ticket_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    events = await queue_service.get_ticket_events(db, current_user, ticket_id)
    return ok(
        [QueueEventResponse.model_validate(e).model_dump(mode="json") for e in events],
        message="Ticket activity events retrieved",
    )


@router.get("/stores/{store_id}/events", response_model=APIResponse[list[dict]])
async def get_store_events(
    store_id: uuid.UUID,
    limit: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    items = await queue_service.get_store_events(db, current_user, store_id, limit=limit)
    return ok(items, message="Store queue activity retrieved")
