from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "hashed_password",
        "current_password",
        "new_password",
        "jwt_secret_key",
        "refresh_token",
        "access_token",
        "token",
        "tracking_token",
        "authorization",
        "cookie",
        "vapid_private_key",
        "p256dh",
        "auth",
    }
)


def sanitize_log_data(data: Any) -> Any:
    """Recursively redact sensitive keys from structured log payloads."""
    if isinstance(data, dict):
        return {
            k: ("[REDACTED]" if str(k).lower() in _SENSITIVE_KEYS else sanitize_log_data(v))
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [sanitize_log_data(item) for item in data]
    return data


class StructuredJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_ctx.get(),
        }
        extra_context = getattr(record, "context", None)
        if isinstance(extra_context, dict):
            payload["context"] = sanitize_log_data(extra_context)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class ReadableFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        req_id = request_id_ctx.get() or "-"
        ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        base = f"{ts} | {record.levelname:<8} | req={req_id[:12]} | {record.name} | {record.getMessage()}"
        extra_context = getattr(record, "context", None)
        if isinstance(extra_context, dict) and extra_context:
            base = f"{base} | {json.dumps(sanitize_log_data(extra_context), default=str)}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


def configure_logging(log_level: str = "INFO", json_logs: bool = False) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(StructuredJsonFormatter() if json_logs else ReadableFormatter())
    root.addHandler(handler)

    # Keep noisy third-party loggers reasonable
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
