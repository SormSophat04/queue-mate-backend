from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
from collections.abc import AsyncGenerator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_DEFAULT_SQLITE_TEST_DB = Path(tempfile.gettempdir()) / "queuemate_pytest.db"

# Ensure test settings are configured before importing app modules
TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL",
    f"sqlite+aiosqlite:///{_DEFAULT_SQLITE_TEST_DB.as_posix()}",
)
os.environ["APP_ENV"] = "test"
os.environ["DEBUG"] = "false"
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["DATABASE_URL_DIRECT"] = TEST_DB_URL
os.environ["JWT_SECRET_KEY"] = "test-only-secret-key-with-sufficient-length-32-chars"
os.environ["ENABLE_BACKGROUND_EXPIRATION_WORKER"] = "false"
os.environ["RATE_LIMIT_ENABLED"] = "true"
os.environ["REDIS_URL"] = ""
os.environ["VAPID_PUBLIC_KEY"] = "test-vapid-public-key"
os.environ["VAPID_PRIVATE_KEY"] = "test-vapid-private-key"
os.environ["VAPID_SUBJECT"] = "mailto:test@queuemate.app"

from app.core.config import get_settings  # noqa: E402
from app.core.rate_limit import rate_limiter  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import (  # noqa: E402
    dispose_engine,
    get_engine,
    get_session_factory,
    is_sqlite_url,
)
from app.main import app  # noqa: E402
from app.models.user import User  # noqa: E402

get_settings.cache_clear()

BACKEND_ROOT = Path(__file__).resolve().parents[1]

_TABLES_TO_TRUNCATE = [
    "audit_logs",
    "platform_settings",
    "business_subscriptions",
    "subscription_plans",
    "notifications",
    "ticket_push_subscriptions",
    "push_subscriptions",
    "table_assignments",
    "queue_events",
    "queue_tickets",
    "queue_counters",
    "restaurant_tables",
    "store_qr_codes",
    "store_settings",
    "store_members",
    "stores",
    "business_members",
    "businesses",
    "auth_tokens",
    "refresh_tokens",
    "users",
]


@pytest.fixture(scope="session", autouse=True)
def apply_migrations() -> None:
    """Prepare the isolated test database schema once per test session."""
    if is_sqlite_url(TEST_DB_URL):
        import app.models  # noqa: F401, PLC0415

        async def _create_sqlite_schema() -> None:
            engine = get_engine()
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.drop_all)
                await conn.run_sync(Base.metadata.create_all)
            await dispose_engine()

        asyncio.run(_create_sqlite_schema())
        return

    env = os.environ.copy()
    env["DATABASE_URL"] = TEST_DB_URL
    env["DATABASE_URL_DIRECT"] = TEST_DB_URL
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"Alembic upgrade failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


@pytest_asyncio.fixture(autouse=True)
async def clean_database() -> AsyncGenerator[None, None]:
    """Reset all tables and rate limiter state before each test for deterministic isolation."""
    await rate_limiter.reset()
    engine = get_engine()
    async with engine.begin() as conn:
        if is_sqlite_url(TEST_DB_URL):
            for table_name in _TABLES_TO_TRUNCATE:
                await conn.execute(text(f"DELETE FROM {table_name}"))  # noqa: S608
        else:
            await conn.execute(
                text(f"TRUNCATE TABLE {', '.join(_TABLES_TO_TRUNCATE)} RESTART IDENTITY CASCADE")
            )
    yield
    await rate_limiter.reset()


@pytest_asyncio.fixture(scope="session", autouse=True)
async def shutdown_engine() -> AsyncGenerator[None, None]:
    yield
    await dispose_engine()


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[httpx.AsyncClient, None]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client


def auth_headers(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


async def create_superuser_and_login(
    db: AsyncSession,
    client: httpx.AsyncClient,
    email: str = "superadmin@queuemate.com",
    password: str = "SuperAdminPass123!",
) -> tuple[User, str]:
    user = User(
        full_name="Platform Super Admin",
        email=email,
        hashed_password=hash_password(password),
        is_active=True,
        is_verified=True,
        is_superuser=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["data"]["tokens"]["access_token"]
    return user, token


async def register_owner_with_business(
    client: httpx.AsyncClient,
    *,
    email: str,
    business_name: str,
    full_name: str = "Owner User",
    password: str = "OwnerPass123!",
) -> dict:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": full_name,
            "email": email,
            "password": password,
            "phone_number": "+1 415-555-0100",
            "business_name": business_name,
            "timezone": "America/Los_Angeles",
        },
    )
    assert resp.status_code == 201, resp.text
    # pyrefly: ignore[no-any-return-explicit]
    return resp.json()["data"]
