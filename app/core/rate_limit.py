from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import defaultdict, deque

from fastapi import Request

from app.core.config import get_settings
from app.core.exceptions import RateLimitExceededError

logger = logging.getLogger("queuemate.rate_limit")


class RateLimiter:
    """Rate limiter backed by Redis when configured, with an asyncio-safe in-memory fallback."""

    def __init__(self) -> None:
        self._memory_buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()
        self._redis_client: object | None = None
        self._redis_checked = False

    async def _get_redis(self):
        if self._redis_checked:
            return self._redis_client
        self._redis_checked = True
        settings = get_settings()
        if not settings.REDIS_URL:
            return None
        try:
            from redis.asyncio import Redis

            client = Redis.from_url(settings.REDIS_URL, encoding="utf-8", decode_responses=True)
            await client.ping()
            self._redis_client = client
            logger.info("Rate limiter connected to Redis")
        except Exception as exc:
            logger.warning(
                "Redis unavailable for rate limiting; using single-instance memory fallback",
                extra={"context": {"error": type(exc).__name__}},
            )
            self._redis_client = None
        return self._redis_client

    async def close(self) -> None:
        if self._redis_client is not None:
            with contextlib.suppress(Exception):
                await self._redis_client.aclose()  # type: ignore[attr-defined]
            self._redis_client = None
            self._redis_checked = False

    async def reset(self) -> None:
        async with self._lock:
            self._memory_buckets.clear()

    async def hit(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        """Record a hit and return (allowed, retry_after_seconds)."""
        settings = get_settings()
        if not settings.RATE_LIMIT_ENABLED:
            return True, 0

        redis_client = await self._get_redis()
        if redis_client is not None:
            try:
                redis_key = f"qm:rl:{key}"
                pipe = redis_client.pipeline()  # type: ignore[attr-defined]
                pipe.incr(redis_key)
                pipe.ttl(redis_key)
                count, ttl = await pipe.execute()
                if count == 1 or ttl < 0:
                    await redis_client.expire(redis_key, window_seconds)  # type: ignore[attr-defined]
                    ttl = window_seconds
                if count > limit:
                    return False, max(1, int(ttl))
                return True, 0
            except Exception as exc:
                logger.warning(
                    "Redis rate limit check failed; falling back to memory",
                    extra={"context": {"error": type(exc).__name__}},
                )

        now = time.monotonic()
        cutoff = now - window_seconds
        async with self._lock:
            bucket = self._memory_buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    async def check_or_raise(
        self, key: str, limit: int, window_seconds: int, message: str | None = None
    ) -> None:
        allowed, retry_after = await self.hit(key, limit, window_seconds)
        if not allowed:
            raise RateLimitExceededError(
                message or "Too many requests. Please try again shortly.",
                retry_after=retry_after,
            )


rate_limiter = RateLimiter()


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


async def enforce_public_rate_limit(
    request: Request, bucket: str = "public", limit: int | None = None
) -> None:
    settings = get_settings()
    effective_limit = limit or settings.PUBLIC_RATE_LIMIT_PER_MINUTE
    ip = get_client_ip(request)
    await rate_limiter.check_or_raise(
        key=f"{bucket}:{ip}",
        limit=effective_limit,
        window_seconds=60,
    )
