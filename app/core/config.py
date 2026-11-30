from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_WEAK_SECRET_PREFIXES = (
    "replace-with",
    "changeme",
    "change-me",
    "secret",
    "dev-secret",
    "insecure",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    APP_NAME: str = "QueueMate API"
    APP_VERSION: str = "1.0.0"
    APP_ENV: Literal["development", "staging", "production", "test"] = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"
    FRONTEND_URL: str = "http://localhost:3000"
    ENABLE_DOCS_IN_PRODUCTION: bool = False
    MAX_REQUEST_BODY_BYTES: int = 1_048_576  # 1 MiB

    # Database (local SQLite by default; set PostgreSQL URL for external DB)
    DATABASE_URL: str = "sqlite+aiosqlite:///./queuemate.db"
    DATABASE_URL_DIRECT: str | None = None
    DATABASE_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DATABASE_MAX_OVERFLOW: int = Field(default=10, ge=0, le=100)
    DATABASE_POOL_RECYCLE: int = Field(default=300, ge=30, le=3600)
    DATABASE_POOL_PRE_PING: bool = True
    DATABASE_ECHO: bool = False

    # Authentication & Security
    JWT_SECRET_KEY: str = "dev-only-change-before-production-32-bytes-minimum"  # noqa: S105
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15, ge=1, le=1440)
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=30, ge=1, le=365)
    TOKEN_ENCRYPTION_KEY: str | None = None

    # CORS
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    CORS_ORIGIN_REGEX: str | None = None

    # Redis (optional; single-instance in-memory fallback when unset)
    REDIS_URL: str | None = None

    # Web Push VAPID
    VAPID_PUBLIC_KEY: str | None = None
    VAPID_PRIVATE_KEY: str | None = None
    VAPID_SUBJECT: str = "mailto:support@queuemate.app"

    # Initial Super Admin & Startup Bootstrap
    INITIAL_SUPER_ADMIN_EMAIL: str | None = None
    INITIAL_SUPER_ADMIN_PASSWORD: str | None = None
    AUTO_MIGRATE_ON_STARTUP: bool = False
    AUTO_SEED_ON_STARTUP: bool = False
    AUTO_SEED_DEMO_DATA: bool = False

    # Rate Limiting
    RATE_LIMIT_ENABLED: bool = True
    PUBLIC_RATE_LIMIT_PER_MINUTE: int = Field(default=60, ge=5, le=10000)
    AUTH_LOGIN_MAX_ATTEMPTS: int = Field(default=10, ge=3, le=100)
    AUTH_LOGIN_WINDOW_SECONDS: int = Field(default=300, ge=30, le=3600)

    # Queue Expiration Background Task
    ENABLE_BACKGROUND_EXPIRATION_WORKER: bool = True
    EXPIRATION_CHECK_INTERVAL_SECONDS: int = Field(default=60, ge=5, le=3600)
    DEFAULT_WAITING_EXPIRE_MINUTES: int = Field(default=180, ge=10, le=1440)

    # Logging
    LOG_LEVEL: str = "INFO"

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str] | None) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(v).strip().rstrip("/") for v in value if str(v).strip()]
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            parsed = json.loads(raw)
            return [str(v).strip().rstrip("/") for v in parsed if str(v).strip()]
        return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]

    @field_validator(
        "DATABASE_URL_DIRECT",
        "REDIS_URL",
        "TOKEN_ENCRYPTION_KEY",
        "CORS_ORIGIN_REGEX",
        "VAPID_PUBLIC_KEY",
        "VAPID_PRIVATE_KEY",
        "INITIAL_SUPER_ADMIN_EMAIL",
        "INITIAL_SUPER_ADMIN_PASSWORD",
        mode="before",
    )
    @classmethod
    def empty_str_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def default_sqlite_when_empty(cls, value: str | None) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return "sqlite+aiosqlite:///./queuemate.db"
        return value.strip()

    @field_validator("FRONTEND_URL")
    @classmethod
    def normalize_frontend_url(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @model_validator(mode="after")
    def validate_production_security(self) -> Settings:
        if self.APP_ENV in ("production", "staging"):
            if self.DEBUG:
                raise ValueError("DEBUG must be false in staging and production environments.")
            secret = self.JWT_SECRET_KEY.strip()
            lowered = secret.lower()
            if len(secret) < 32 or any(
                lowered.startswith(prefix) for prefix in _WEAK_SECRET_PREFIXES
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must be a strong, non-default secret of at least 32 characters in production."
                )
            if "*" in self.CORS_ORIGINS:
                raise ValueError("Wildcard CORS_ORIGINS ('*') is forbidden in production.")
        return self

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def docs_enabled(self) -> bool:
        return not self.is_production or self.ENABLE_DOCS_IN_PRODUCTION

    @property
    def vapid_configured(self) -> bool:
        return bool(self.VAPID_PUBLIC_KEY and self.VAPID_PRIVATE_KEY and self.VAPID_SUBJECT)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
