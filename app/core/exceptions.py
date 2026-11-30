from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError

logger = logging.getLogger("queuemate.exceptions")


class AppException(Exception):
    def __init__(
        self,
        message: str,
        code: str = "APPLICATION_ERROR",
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}


class BadRequestError(AppException):
    def __init__(
        self, message: str, code: str = "BAD_REQUEST", details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(
            message, code=code, status_code=status.HTTP_400_BAD_REQUEST, details=details
        )


class UnauthorizedError(AppException):
    def __init__(
        self,
        message: str = "Authentication required",
        code: str = "UNAUTHORIZED",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message, code=code, status_code=status.HTTP_401_UNAUTHORIZED, details=details
        )


class ForbiddenError(AppException):
    def __init__(
        self,
        message: str = "You do not have permission to perform this action",
        code: str = "FORBIDDEN",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, status_code=status.HTTP_403_FORBIDDEN, details=details)


class NotFoundError(AppException):
    def __init__(
        self,
        message: str = "Resource not found",
        code: str = "NOT_FOUND",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, status_code=status.HTTP_404_NOT_FOUND, details=details)


class ConflictError(AppException):
    def __init__(
        self, message: str, code: str = "CONFLICT", details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message, code=code, status_code=status.HTTP_409_CONFLICT, details=details)


class InvalidQueueTransitionError(AppException):
    def __init__(
        self,
        message: str = "Invalid queue status transition",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="INVALID_QUEUE_TRANSITION",
            status_code=status.HTTP_409_CONFLICT,
            details=details,
        )


class PlanLimitExceededError(AppException):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            code="PLAN_LIMIT_EXCEEDED",
            status_code=status.HTTP_403_FORBIDDEN,
            details=details,
        )


class RateLimitExceededError(AppException):
    def __init__(
        self,
        message: str = "Too many requests. Please try again shortly.",
        retry_after: int | None = None,
    ) -> None:
        details = {"retry_after_seconds": retry_after} if retry_after is not None else {}
        super().__init__(
            message,
            code="RATE_LIMIT_EXCEEDED",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            details=details,
        )


class ServiceUnavailableError(AppException):
    def __init__(
        self, message: str = "Service temporarily unavailable", code: str = "SERVICE_UNAVAILABLE"
    ) -> None:
        super().__init__(message, code=code, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)


def build_error_payload(
    message: str, code: str, details: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "success": False,
        "message": message,
        "error": {
            "code": code,
            "details": details or {},
        },
    }


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppException)
    async def handle_app_exception(_request: Request, exc: AppException) -> JSONResponse:
        headers: dict[str, str] = {}
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            headers["WWW-Authenticate"] = "Bearer"
        if exc.code == "RATE_LIMIT_EXCEEDED" and "retry_after_seconds" in exc.details:
            headers["Retry-After"] = str(exc.details["retry_after_seconds"])
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(exc.message, exc.code, exc.details),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        formatted_errors = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", []))
            formatted_errors.append(
                {
                    "field": loc,
                    "message": err.get("msg", "Invalid value"),
                    "type": err.get("type", "value_error"),
                }
            )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=build_error_payload(
                "Validation failed for the submitted request",
                "VALIDATION_ERROR",
                {"errors": formatted_errors},
            ),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(_request: Request, exc: HTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "Request failed"
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(message, f"HTTP_{exc.status_code}", {}),
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(_request: Request, exc: IntegrityError) -> JSONResponse:
        logger.warning(
            "Database integrity error", extra={"context": {"error_type": type(exc).__name__}}
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=build_error_payload(
                "The operation conflicts with an existing record or constraint.",
                "DATABASE_CONFLICT",
                {},
            ),
        )

    @app.exception_handler(OperationalError)
    async def handle_operational_error(_request: Request, exc: OperationalError) -> JSONResponse:
        logger.error(
            "Database operational error", extra={"context": {"error_type": type(exc).__name__}}
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=build_error_payload(
                "Database service is temporarily unavailable.",
                "DATABASE_UNAVAILABLE",
                {},
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled application error", extra={"context": {"error_type": type(exc).__name__}}
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_payload(
                "An unexpected internal error occurred.",
                "INTERNAL_SERVER_ERROR",
                {},
            ),
        )
