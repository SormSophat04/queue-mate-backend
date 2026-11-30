from __future__ import annotations

import contextlib
import logging
import ssl
from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import Settings, get_settings

logger = logging.getLogger("queuemate.db")

# Libpq query parameters that asyncpg does not accept in DSN query args
_LIBPQ_ONLY_PARAMS = frozenset(
    {
        "sslmode",
        "sslrootcert",
        "sslcert",
        "sslkey",
        "sslcrl",
        "channel_binding",
        "connect_timeout",
        "options",
        "gssencmode",
        "target_session_attrs",
        "application_name",
        "keepalives",
        "keepalives_idle",
        "keepalives_interval",
        "keepalives_count",
    }
)


def prepare_asyncpg_url_and_connect_args(raw_database_url: str) -> tuple[URL, dict[str, Any]]:
    """
    Normalize a Neon/PostgreSQL connection string for SQLAlchemy + asyncpg.

    - Converts postgres:// or postgresql:// to postgresql+asyncpg://
    - Preserves URL-encoded credentials cleanly via SQLAlchemy URL parsing
    - Maps libpq sslmode to asyncpg's `ssl` connect_arg
    - Strips libpq-only parameters (e.g., channel_binding, sslmode) so asyncpg does not reject them
    - Disables prepared statement caching automatically for Neon PgBouncer pooled endpoints (-pooler.)
    """
    url = make_url(raw_database_url.strip())

    driver = url.drivername
    if driver in ("postgres", "postgresql", "postgresql+psycopg", "postgresql+psycopg2"):
        url = url.set(drivername="postgresql+asyncpg")
    elif driver != "postgresql+asyncpg":
        raise ValueError(f"Unsupported database driver '{driver}'. Expected PostgreSQL.")

    query = dict(url.query)
    connect_args: dict[str, Any] = {}

    sslmode = str(query.get("sslmode", "")).lower()
    if sslmode == "disable":
        connect_args["ssl"] = False
    elif sslmode in ("require", "prefer"):
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
        connect_args["ssl"] = ssl_ctx
    elif sslmode in ("verify-ca", "verify-full"):
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = sslmode == "verify-full"
        ssl_ctx.verify_mode = ssl.CERT_REQUIRED
        connect_args["ssl"] = ssl_ctx
    elif url.host and url.host.endswith(".neon.tech"):
        # Neon always requires TLS even if sslmode was omitted
        ssl_ctx = ssl.create_default_context()
        connect_args["ssl"] = ssl_ctx

    if "connect_timeout" in query:
        with contextlib.suppress(ValueError):
            connect_args["timeout"] = float(str(query["connect_timeout"]))

    if "application_name" in query:
        connect_args["server_settings"] = {"application_name": str(query["application_name"])}

    # PgBouncer transaction poolers (Neon -pooler., Supabase .pooler. / port 6543) require disabling statement cache
    if url.host and ("-pooler." in url.host or ".pooler." in url.host or url.port == 6543):
        connect_args["statement_cache_size"] = 0

    cleaned_query = {k: v for k, v in query.items() if k not in _LIBPQ_ONLY_PARAMS}
    normalized_url = url.set(query=cleaned_query)
    return normalized_url, connect_args


def build_async_engine(
    raw_database_url: str,
    *,
    settings: Settings | None = None,
    use_null_pool: bool = False,
) -> AsyncEngine:
    cfg = settings or get_settings()
    url, connect_args = prepare_asyncpg_url_and_connect_args(raw_database_url)

    kwargs: dict[str, Any] = {
        "echo": cfg.DATABASE_ECHO,
        "connect_args": connect_args,
        "pool_pre_ping": cfg.DATABASE_POOL_PRE_PING,
    }
    if use_null_pool:
        kwargs["poolclass"] = NullPool
    else:
        kwargs["pool_size"] = cfg.DATABASE_POOL_SIZE
        kwargs["max_overflow"] = cfg.DATABASE_MAX_OVERFLOW
        kwargs["pool_recycle"] = cfg.DATABASE_POOL_RECYCLE

    return create_async_engine(url, **kwargs)


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine, _session_factory
    if _engine is None:
        settings = get_settings()
        _engine = build_async_engine(settings.DATABASE_URL, settings=settings)
        _session_factory = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def check_database_health() -> bool:
    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.error(
            "Database readiness check failed", extra={"context": {"error": type(exc).__name__}}
        )
        return False
