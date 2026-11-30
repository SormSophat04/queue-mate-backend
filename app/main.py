from __future__ import annotations

import asyncio
import logging
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.v1.api import api_router
from app.core.config import get_settings
from app.core.exceptions import build_error_payload, register_exception_handlers
from app.core.logging import configure_logging, request_id_ctx
from app.core.rate_limit import rate_limiter
from app.db.base import Base
from app.db.seed import seed_database_in_session
from app.db.session import (
    check_database_health,
    dispose_engine,
    get_engine,
    get_session_factory,
    is_sqlite_url,
)
from app.tasks.expiration import expiration_worker
from app.websocket.manager import ws_manager
from app.websocket.routes import router as ws_router

logger = logging.getLogger("queuemate.app")
BACKEND_ROOT = Path(__file__).resolve().parents[1]


class RequestContextAndSecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        settings = get_settings()
        req_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        token = request_id_ctx.set(req_id)

        content_length = request.headers.get("content-length")
        if (
            content_length
            and content_length.isdigit()
            and int(content_length) > settings.MAX_REQUEST_BODY_BYTES
        ):
            request_id_ctx.reset(token)
            return JSONResponse(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                content=build_error_payload(
                    "Request payload exceeds maximum allowed size.",
                    "PAYLOAD_TOO_LARGE",
                    {"max_bytes": settings.MAX_REQUEST_BODY_BYTES},
                ),
                headers={"X-Request-ID": req_id},
            )

        started = time.perf_counter()
        try:
            response: Response = await call_next(request)
        except Exception as exc:
            logger.exception(
                "Unhandled application error",
                extra={"context": {"error_type": type(exc).__name__}},
            )
            response = JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content=build_error_payload(
                    "An unexpected internal error occurred.",
                    "INTERNAL_SERVER_ERROR",
                    {},
                ),
            )
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            logger.info(
                "HTTP request handled",
                extra={
                    "context": {
                        "method": request.method,
                        "path": request.url.path,
                        "duration_ms": duration_ms,
                    }
                },
            )
            request_id_ctx.reset(token)

        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_logging(log_level=settings.LOG_LEVEL, json_logs=settings.is_production)
    logger.info(
        "Starting QueueMate API",
        extra={"context": {"env": settings.APP_ENV, "version": settings.APP_VERSION}},
    )
    if is_sqlite_url(settings.DATABASE_URL):
        try:
            import app.models  # noqa: F401, PLC0415

            engine = get_engine()
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("Local SQLite schema initialized")

            sqlite_seed_cfg = settings.model_copy(
                update={
                    "INITIAL_SUPER_ADMIN_EMAIL": settings.INITIAL_SUPER_ADMIN_EMAIL
                    or "admin@queuemate.com",
                    "INITIAL_SUPER_ADMIN_PASSWORD": settings.INITIAL_SUPER_ADMIN_PASSWORD
                    or "AdminPass123!",  # noqa: S105
                }
            )
            session_factory = get_session_factory()
            async with session_factory() as db:
                await seed_database_in_session(
                    db,
                    settings=sqlite_seed_cfg,
                    with_demo=True,
                    force=False,
                    allow_demo_in_production=True,
                )
            logger.info("Local SQLite default data verified")
        except Exception as exc:
            logger.exception(
                "Local SQLite initialization failed",
                extra={"context": {"error": f"{type(exc).__name__}: {exc}"}},
            )
    else:
        if settings.AUTO_MIGRATE_ON_STARTUP:
            try:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "alembic",
                    "upgrade",
                    "head",
                    cwd=str(BACKEND_ROOT),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await proc.communicate()
                if proc.returncode == 0:
                    logger.info("Startup Alembic migrations applied successfully")
                else:
                    logger.error(
                        "Startup Alembic migration failed",
                        extra={
                            "context": {
                                "returncode": proc.returncode,
                                "stderr": stderr.decode(errors="replace")[-500:],
                                "stdout": stdout.decode(errors="replace")[-500:],
                            }
                        },
                    )
            except Exception as exc:
                logger.error(
                    "Startup Alembic migration error",
                    extra={"context": {"error": f"{type(exc).__name__}: {exc}"}},
                )
        if settings.AUTO_SEED_ON_STARTUP:
            try:
                session_factory = get_session_factory()
                async with session_factory() as db:
                    await seed_database_in_session(
                        db,
                        settings=settings,
                        with_demo=settings.AUTO_SEED_DEMO_DATA,
                        force=settings.AUTO_SEED_DEMO_DATA,
                    )
            except Exception as exc:
                logger.error(
                    "Startup database seeding failed (ensure Alembic migrations are applied)",
                    extra={"context": {"error": f"{type(exc).__name__}: {exc}"}},
                )
    await ws_manager.start()
    await expiration_worker.start()
    try:
        yield
    finally:
        logger.info("Shutting down QueueMate API")
        await expiration_worker.stop()
        await ws_manager.stop()
        await rate_limiter.close()
        await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    docs_url = "/docs" if settings.docs_enabled else None
    redoc_url = "/redoc" if settings.docs_enabled else None
    openapi_url = "/openapi.json" if settings.docs_enabled else None

    application = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Multi-tenant SaaS restaurant queue management backend powered by FastAPI.",
        lifespan=lifespan,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
    )

    application.add_middleware(RequestContextAndSecurityHeadersMiddleware)

    if settings.CORS_ORIGINS or settings.CORS_ORIGIN_REGEX:
        allow_credentials = "*" not in settings.CORS_ORIGINS
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.CORS_ORIGINS,
            allow_origin_regex=settings.CORS_ORIGIN_REGEX,
            allow_credentials=allow_credentials,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        )

    register_exception_handlers(application)

    application.include_router(api_router, prefix=settings.API_V1_PREFIX)
    application.include_router(ws_router)

    @application.get("/", tags=["Health"])
    async def root():
        return {
            "success": True,
            "message": f"{settings.APP_NAME} is running",
            "data": {
                "service": settings.APP_NAME,
                "version": settings.APP_VERSION,
                "api_prefix": settings.API_V1_PREFIX,
            },
            "meta": None,
        }

    @application.get("/health", tags=["Health"])
    async def health():
        db_ok = await check_database_health()
        status_code = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(
            status_code=status_code,
            content={
                "success": db_ok,
                "message": "Healthy" if db_ok else "Degraded",
                "data": {
                    "status": "ok" if db_ok else "degraded",
                    "database": "up" if db_ok else "down",
                },
                "meta": None,
            },
        )

    @application.get("/health/live", tags=["Health"])
    async def health_live():
        return {
            "success": True,
            "message": "Alive",
            "data": {"status": "alive"},
            "meta": None,
        }

    @application.get("/health/ready", tags=["Health"])
    async def health_ready():
        db_ok = await check_database_health()
        if not db_ok:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content=build_error_payload(
                    "Service dependencies are not ready", "NOT_READY", {"database": "down"}
                ),
            )
        return {
            "success": True,
            "message": "Ready",
            "data": {"status": "ready", "database": "up"},
            "meta": None,
        }

    return application


app = create_app()
