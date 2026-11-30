from __future__ import annotations

import ssl
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import UnauthorizedError
from app.core.security import (
    create_access_token,
    decode_access_token,
    decrypt_token,
    encrypt_token,
    hash_password,
    verify_password,
)
from app.db.session import (
    is_sqlite_url,
    prepare_asyncpg_url_and_connect_args,
    prepare_sqlite_url,
)


def test_sqlite_url_normalization_and_empty_default(tmp_path):
    db_file = tmp_path / "local.db"
    raw = f"sqlite:///{db_file.as_posix()}"
    assert is_sqlite_url(raw) is True
    url = prepare_sqlite_url(raw)
    assert url.drivername == "sqlite+aiosqlite"
    assert url.database == str(db_file)

    cfg = Settings(DATABASE_URL="")
    assert is_sqlite_url(cfg.DATABASE_URL) is True


def test_neon_pooled_url_normalization():
    raw = (
        "postgresql://neondb_owner:p%40ss%3Aword@ep-cool-rain-1234-pooler.us-east-2.aws.neon.tech"
        "/neondb?sslmode=require&channel_binding=require"
    )
    url, connect_args = prepare_asyncpg_url_and_connect_args(raw)

    assert url.drivername == "postgresql+asyncpg"
    assert url.username == "neondb_owner"
    assert url.password == "p@ss:word"
    assert "sslmode" not in url.query
    assert "channel_binding" not in url.query
    assert isinstance(connect_args["ssl"], ssl.SSLContext)
    assert connect_args["statement_cache_size"] == 0


def test_neon_direct_url_normalization():
    raw = "postgres://user:secret@ep-cool-rain-1234.us-east-2.aws.neon.tech/neondb?sslmode=verify-full"
    url, connect_args = prepare_asyncpg_url_and_connect_args(raw)

    assert url.drivername == "postgresql+asyncpg"
    assert "statement_cache_size" not in connect_args
    assert isinstance(connect_args["ssl"], ssl.SSLContext)
    assert connect_args["ssl"].verify_mode == ssl.CERT_REQUIRED


def test_production_config_rejects_weak_secrets_and_wildcard_cors():
    with pytest.raises(ValidationError):
        Settings(APP_ENV="production", DEBUG=False, JWT_SECRET_KEY="changeme")

    with pytest.raises(ValidationError):
        Settings(
            APP_ENV="production",
            DEBUG=True,
            JWT_SECRET_KEY="a" * 48,
            CORS_ORIGINS=["https://app.queuemate.com"],
        )

    with pytest.raises(ValidationError):
        Settings(
            APP_ENV="production",
            DEBUG=False,
            JWT_SECRET_KEY="a" * 48,
            CORS_ORIGINS=["*"],
        )

    valid = Settings(
        APP_ENV="production",
        DEBUG=False,
        JWT_SECRET_KEY="x" * 48,
        CORS_ORIGINS="https://app.queuemate.com,https://admin.queuemate.com",
    )
    assert valid.CORS_ORIGINS == ["https://app.queuemate.com", "https://admin.queuemate.com"]
    assert valid.docs_enabled is False


def test_dotenv_comma_separated_cors_origins(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000\n",
        encoding="utf-8",
    )
    cfg = Settings(_env_file=env_file)
    assert cfg.CORS_ORIGINS == ["http://localhost:3000", "http://127.0.0.1:3000"]


def test_argon2id_hashing_and_token_encryption():
    hashed = hash_password("MyStrongP@ssword99")
    assert hashed.startswith("$argon2id$")
    assert verify_password("MyStrongP@ssword99", hashed) is True
    assert verify_password("WrongPassword", hashed) is False

    raw = "opaque-qr-secret-token-value"
    enc = encrypt_token(raw)
    assert enc != raw
    assert decrypt_token(enc) == raw
    assert decrypt_token("invalid-ciphertext") is None


def test_expired_jwt_is_rejected():
    from uuid import uuid4

    cfg = Settings(APP_ENV="test", JWT_SECRET_KEY="z" * 48)
    token, _ = create_access_token(user_id=uuid4(), settings=cfg)
    payload = decode_access_token(token, settings=cfg)
    assert payload["type"] == "access"

    expired = jwt.encode(
        {
            "sub": str(uuid4()),
            "jti": str(uuid4()),
            "type": "access",
            "iss": "queuemate-api",
            "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
        },
        cfg.JWT_SECRET_KEY,
        algorithm=cfg.JWT_ALGORITHM,
    )
    with pytest.raises(UnauthorizedError) as exc_info:
        decode_access_token(expired, settings=cfg)
    assert exc_info.value.code == "TOKEN_EXPIRED"


async def test_health_and_security_headers(client):
    root = await client.get("/")
    assert root.status_code == 200
    assert root.json()["success"] is True
    assert "X-Request-ID" in root.headers
    assert root.headers["X-Content-Type-Options"] == "nosniff"
    assert root.headers["X-Frame-Options"] == "DENY"

    live = await client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["data"]["status"] == "alive"

    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["data"]["database"] == "up"

    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json()["data"]["status"] == "ok"
