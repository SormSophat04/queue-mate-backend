from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import enforce_public_rate_limit
from app.db.dependencies import RequestContext, get_current_user, get_request_context
from app.db.session import get_db
from app.models.user import RefreshToken, User
from app.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    DeactivateAccountRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
    ResetPasswordRequest,
    SessionInfoResponse,
    TokenPairResponse,
    UserProfileResponse,
    VerifyEmailRequest,
)
from app.schemas.common import APIResponse, ok
from app.services import auth_service
from app.utils.time import utc_now

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register", response_model=APIResponse[AuthResponse], status_code=status.HTTP_201_CREATED
)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await enforce_public_rate_limit(request, bucket="auth-register", limit=15)
    result = await auth_service.register_user(db, payload, ctx)
    return ok(result.model_dump(mode="json"), message="Account registered successfully")


@router.post("/login", response_model=APIResponse[AuthResponse])
async def login(
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    result = await auth_service.login_user(db, payload, ctx)
    return ok(result.model_dump(mode="json"), message="Signed in successfully")


@router.post("/refresh", response_model=APIResponse[TokenPairResponse])
async def refresh_token(
    payload: RefreshTokenRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await enforce_public_rate_limit(request, bucket="auth-refresh", limit=30)
    tokens = await auth_service.refresh_session(db, payload, ctx)
    return ok(tokens.model_dump(mode="json"), message="Token refreshed successfully")


@router.post("/logout", response_model=APIResponse[dict])
async def logout(
    payload: LogoutRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await auth_service.logout_user(db, current_user, payload, ctx)
    return ok({"revoked": True}, message="Logged out successfully")


@router.get("/me", response_model=APIResponse[UserProfileResponse])
async def get_me(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    profile = await auth_service.build_user_profile(db, current_user)
    return ok(profile.model_dump(mode="json"), message="Current user retrieved")


@router.get("/sessions", response_model=APIResponse[list[SessionInfoResponse]])
async def list_active_sessions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    now = utc_now()
    rows = list(
        await db.scalars(
            select(RefreshToken)
            .where(
                RefreshToken.user_id == current_user.id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .order_by(RefreshToken.created_at.desc())
        )
    )
    items = [SessionInfoResponse.model_validate(row).model_dump(mode="json") for row in rows]
    return ok(items, message="Active sessions retrieved")


@router.post("/change-password", response_model=APIResponse[dict])
async def change_password(
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await auth_service.change_password(db, current_user, payload, ctx)
    return ok({"changed": True}, message="Password changed successfully. Please sign in again.")


@router.post("/forgot-password", response_model=APIResponse[dict])
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await enforce_public_rate_limit(request, bucket="auth-forgot", limit=10)
    dev_token = await auth_service.request_password_reset(db, payload, ctx)
    data: dict[str, object] = {"submitted": True}
    if dev_token is not None:
        data["reset_token"] = dev_token
    return ok(
        data,
        message=(
            "If an active account exists for that email, a password reset link has been prepared."
        ),
    )


@router.post("/reset-password", response_model=APIResponse[dict])
async def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await enforce_public_rate_limit(request, bucket="auth-reset", limit=10)
    await auth_service.reset_password(db, payload, ctx)
    return ok({"reset": True}, message="Password has been reset successfully")


@router.post("/verify-email", response_model=APIResponse[dict])
async def verify_email(
    payload: VerifyEmailRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await enforce_public_rate_limit(request, bucket="auth-verify", limit=20)
    await auth_service.verify_email(db, payload, ctx)
    return ok({"verified": True}, message="Email address verified successfully")


@router.post("/deactivate", response_model=APIResponse[dict])
async def deactivate_account(
    payload: DeactivateAccountRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    await auth_service.deactivate_account(db, current_user, payload, ctx)
    return ok({"deactivated": True}, message="Account deactivated successfully")
