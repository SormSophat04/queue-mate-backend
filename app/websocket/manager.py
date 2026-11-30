from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from app.core.config import get_settings
from app.utils.time import utc_now

logger = logging.getLogger("queuemate.websocket")

REDIS_WS_CHANNEL = "queuemate:ws:events"


class ConnectionManager:
    """
    Manages WebSocket subscriptions for store dashboards and customer trackers.

    When REDIS_URL is configured, events are published to Redis Pub/Sub so multiple
    API worker instances fan out real-time messages seamlessly. Without Redis, a
    single-instance in-memory broadcast fallback is used.
    """

    def __init__(self) -> None:
        self._channels: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()
        self._redis_pub: Any = None
        self._redis_sub_task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        settings = get_settings()
        if not settings.REDIS_URL:
            logger.info(
                "WebSocket manager running in single-instance in-memory mode (REDIS_URL not set)"
            )
            return

        try:
            from redis.asyncio import Redis

            self._redis_pub = Redis.from_url(
                settings.REDIS_URL, encoding="utf-8", decode_responses=True
            )
            await self._redis_pub.ping()
            self._redis_sub_task = asyncio.create_task(self._redis_listener(settings.REDIS_URL))
            logger.info("WebSocket manager connected to Redis Pub/Sub")
        except Exception as exc:
            logger.warning(
                "Redis unavailable for WebSocket Pub/Sub; falling back to single-instance mode",
                extra={"context": {"error": type(exc).__name__}},
            )
            self._redis_pub = None

    async def stop(self) -> None:
        self._running = False
        if self._redis_sub_task is not None:
            self._redis_sub_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._redis_sub_task
            self._redis_sub_task = None
        if self._redis_pub is not None:
            with contextlib.suppress(Exception):
                await self._redis_pub.aclose()
            self._redis_pub = None

    async def _redis_listener(self, redis_url: str) -> None:
        from redis.asyncio import Redis

        while self._running:
            sub_client: Any = None
            pubsub: Any = None
            try:
                sub_client = Redis.from_url(redis_url, encoding="utf-8", decode_responses=True)
                pubsub = sub_client.pubsub()
                await pubsub.subscribe(REDIS_WS_CHANNEL)
                async for message in pubsub.listen():
                    if not self._running:
                        break
                    if message.get("type") != "message":
                        continue
                    raw_data = message.get("data")
                    if not isinstance(raw_data, str):
                        continue
                    try:
                        envelope = json.loads(raw_data)
                        channel = envelope["channel"]
                        payload = envelope["message"]
                        await self._deliver_local(channel, payload)
                    except Exception:
                        logger.warning("Malformed message received on Redis WebSocket channel")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Redis WebSocket subscriber disconnected; retrying",
                    extra={"context": {"error": type(exc).__name__}},
                )
                await asyncio.sleep(2.0)
            finally:
                if pubsub is not None:
                    with contextlib.suppress(Exception):
                        await pubsub.close()
                if sub_client is not None:
                    with contextlib.suppress(Exception):
                        await sub_client.aclose()

    async def connect(self, channel: str, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._channels[channel].add(websocket)

    async def disconnect(self, channel: str, websocket: WebSocket) -> None:
        async with self._lock:
            sockets = self._channels.get(channel)
            if sockets:
                sockets.discard(websocket)
                if not sockets:
                    self._channels.pop(channel, None)

    async def _deliver_local(self, channel: str, message: dict[str, Any]) -> None:
        async with self._lock:
            sockets = list(self._channels.get(channel, ()))
        if not sockets:
            return

        stale: list[WebSocket] = []
        serialized = json.dumps(message, default=str)
        for ws in sockets:
            try:
                await ws.send_text(serialized)
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                current = self._channels.get(channel)
                if current:
                    for ws in stale:
                        current.discard(ws)
                    if not current:
                        self._channels.pop(channel, None)

    async def publish(self, channel: str, event: str, data: dict[str, Any]) -> None:
        message = {
            "event": event,
            "data": data,
            "timestamp": utc_now().isoformat(),
        }
        if self._redis_pub is not None:
            try:
                envelope = json.dumps({"channel": channel, "message": message}, default=str)
                await self._redis_pub.publish(REDIS_WS_CHANNEL, envelope)
                return
            except Exception as exc:
                logger.warning(
                    "Redis publish failed; delivering locally",
                    extra={"context": {"error": type(exc).__name__}},
                )
        await self._deliver_local(channel, message)

    async def publish_store_event(self, store_id: str, event: str, data: dict[str, Any]) -> None:
        await self.publish(f"store:{store_id}", event, data)

    async def publish_customer_event(
        self, tracking_token_hash: str, event: str, data: dict[str, Any]
    ) -> None:
        await self.publish(f"ticket:{tracking_token_hash}", event, data)


ws_manager = ConnectionManager()
