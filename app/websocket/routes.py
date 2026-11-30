from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.core.exceptions import AppException
from app.core.permissions import Permission
from app.core.security import decode_access_token, hash_token
from app.db.dependencies import verify_store_access
from app.db.session import get_session_factory
from app.models.queue import QueueTicket
from app.models.user import User
from app.services.queue_service import get_public_ticket_status
from app.websocket.manager import ws_manager

logger = logging.getLogger("queuemate.ws_routes")

router = APIRouter(tags=["WebSockets"])


def _extract_ws_token(websocket: WebSocket) -> str | None:
    query_token = websocket.query_params.get("token")
    if query_token:
        return query_token.strip()
    auth_header = websocket.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


@router.websocket("/ws/v1/stores/{store_id}")
async def store_websocket(websocket: WebSocket, store_id: uuid.UUID) -> None:
    token = _extract_ws_token(websocket)
    if not token:
        await websocket.close(code=4401, reason="Authentication token required")
        return

    try:
        payload = decode_access_token(token)
        user_id = uuid.UUID(str(payload["sub"]))
    except (AppException, ValueError, KeyError):
        await websocket.close(code=4401, reason="Invalid or expired token")
        return

    session_factory = get_session_factory()
    async with session_factory() as db:
        user = await db.scalar(select(User).where(User.id == user_id))
        if user is None or not user.is_active or user.deleted_at is not None:
            await websocket.close(code=4401, reason="User account inactive")
            return
        try:
            await verify_store_access(db, user, store_id, Permission.QUEUE_READ)
        except AppException:
            await websocket.close(code=4403, reason="Forbidden store access")
            return

    channel = f"store:{store_id}"
    await ws_manager.connect(channel, websocket)
    try:
        await websocket.send_json(
            {"event": "connection.established", "data": {"store_id": str(store_id)}}
        )
        while True:
            text = await websocket.receive_text()
            if text.strip().lower() == "ping":
                await websocket.send_json({"event": "pong", "data": {}})
    except WebSocketDisconnect:
        pass
    finally:
        await ws_manager.disconnect(channel, websocket)


@router.websocket("/ws/v1/customers/{tracking_token}")
async def customer_websocket(websocket: WebSocket, tracking_token: str) -> None:
    token_hash = hash_token(tracking_token.strip())
    session_factory = get_session_factory()

    async with session_factory() as db:
        ticket = await db.scalar(
            select(QueueTicket).where(QueueTicket.tracking_token_hash == token_hash)
        )
        if ticket is None:
            await websocket.close(code=4404, reason="Invalid tracking token")
            return
        snapshot = await get_public_ticket_status(db, tracking_token)

    channel = f"ticket:{token_hash}"
    await ws_manager.connect(channel, websocket)
    try:
        await websocket.send_json(
            {"event": "queue.snapshot", "data": snapshot.model_dump(mode="json")}
        )
        while True:
            text = await websocket.receive_text()
            if text.strip().lower() == "ping":
                await websocket.send_json({"event": "pong", "data": {}})
    except WebSocketDisconnect:
        pass
    finally:
        await ws_manager.disconnect(channel, websocket)
