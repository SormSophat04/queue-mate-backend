from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings, get_settings
from app.core.exceptions import UnauthorizedError

_password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


def hash_password(plain_password: str) -> str:
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return _password_hasher.verify(hashed_password, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(hashed_password: str) -> bool:
    return _password_hasher.check_needs_rehash(hashed_password)


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a high-entropy URL-safe unpredictable token."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """Return hex-encoded SHA-256 hash suitable for indexed DB lookup."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_token(raw_token), expected_hash)


def _get_fernet(settings: Settings | None = None) -> Fernet:
    cfg = settings or get_settings()
    if cfg.TOKEN_ENCRYPTION_KEY:
        raw_key = cfg.TOKEN_ENCRYPTION_KEY.encode("utf-8")
        try:
            return Fernet(raw_key)
        except ValueError:
            derived = hashlib.sha256(raw_key).digest()
            return Fernet(base64.urlsafe_b64encode(derived))
    derived = hashlib.sha256(f"queuemate-qr-enc:{cfg.JWT_SECRET_KEY}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_token(raw_token: str, settings: Settings | None = None) -> str:
    return _get_fernet(settings).encrypt(raw_token.encode("utf-8")).decode("utf-8")


def decrypt_token(ciphertext: str, settings: Settings | None = None) -> str | None:
    try:
        return _get_fernet(settings).decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return None


def create_access_token(
    *,
    user_id: uuid.UUID,
    is_superuser: bool = False,
    settings: Settings | None = None,
) -> tuple[str, int]:
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    expires_delta = timedelta(minutes=cfg.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    expire_at = now + expires_delta
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "jti": str(uuid.uuid4()),
        "type": "access",
        "iss": "queuemate-api",
        "iat": int(now.timestamp()),
        "exp": int(expire_at.timestamp()),
        "su": is_superuser,
    }
    encoded = jwt.encode(payload, cfg.JWT_SECRET_KEY, algorithm=cfg.JWT_ALGORITHM)
    return encoded, int(expires_delta.total_seconds())


def decode_access_token(token: str, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    try:
        payload = jwt.decode(
            token,
            cfg.JWT_SECRET_KEY,
            algorithms=[cfg.JWT_ALGORITHM],
            issuer="queuemate-api",
            options={"require": ["sub", "exp", "iat", "jti", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Access token has expired", code="TOKEN_EXPIRED") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("Invalid authentication token", code="INVALID_TOKEN") from exc

    if payload.get("type") != "access":
        raise UnauthorizedError("Invalid token type", code="INVALID_TOKEN_TYPE")
    return payload
