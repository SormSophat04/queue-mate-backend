from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
)
from app.core.permissions import BusinessRole, StoreRole
from app.core.rate_limit import rate_limiter
from app.core.security import (
    create_access_token,
    encrypt_token,
    generate_opaque_token,
    hash_password,
    hash_token,
    password_needs_rehash,
    verify_password,
)
from app.db.dependencies import RequestContext, resolve_user_primary_role
from app.models.audit import PlatformSettings
from app.models.business import Business, BusinessMember
from app.models.enums import (
    AuthTokenPurpose,
    BillingInterval,
    BusinessStatus,
    MembershipStatus,
    QRCodeStatus,
    StoreStatus,
    SubscriptionStatus,
    SubscriptionTier,
)
from app.models.store import Store, StoreMember, StoreQRCode, StoreSettings
from app.models.subscription import BusinessSubscription, SubscriptionPlan
from app.models.user import AuthToken, RefreshToken, User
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
    TokenPairResponse,
    UpdateProfileRequest,
    UserMembershipSummary,
    UserProfileResponse,
    UserStoreAssignmentSummary,
    VerifyEmailRequest,
)
from app.services.audit_service import record_audit_log
from app.utils.time import default_opening_hours, slugify, utc_now

logger = logging.getLogger("queuemate.auth")


async def build_user_profile(db: AsyncSession, user: User) -> UserProfileResponse:
    primary_role = await resolve_user_primary_role(db, user)

    bm_rows = (
        await db.execute(
            select(BusinessMember, Business.name)
            .join(Business, Business.id == BusinessMember.business_id)
            .where(
                BusinessMember.user_id == user.id,
                BusinessMember.status == MembershipStatus.ACTIVE,
            )
        )
    ).all()
    memberships = [
        UserMembershipSummary(
            business_id=bm.business_id,
            business_name=biz_name,
            role=bm.role.value,
            status=bm.status.value,
        )
        for bm, biz_name in bm_rows
    ]

    sm_rows = (
        await db.execute(
            select(StoreMember, Store.name, Store.business_id)
            .join(Store, Store.id == StoreMember.store_id)
            .where(
                StoreMember.user_id == user.id,
                StoreMember.status == MembershipStatus.ACTIVE,
            )
        )
    ).all()
    store_assignments = [
        UserStoreAssignmentSummary(
            store_id=sm.store_id,
            business_id=biz_id,
            store_name=store_name,
            role=sm.role.value,
            status=sm.status.value,
        )
        for sm, store_name, biz_id in sm_rows
    ]

    return UserProfileResponse(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        phone_number=user.phone_number,
        profile_image=user.profile_image,
        is_active=user.is_active,
        is_verified=user.is_verified,
        is_superuser=user.is_superuser,
        primary_role=primary_role,
        memberships=memberships,
        store_assignments=store_assignments,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


async def _issue_token_pair(
    db: AsyncSession,
    user: User,
    ctx: RequestContext,
    family_id: uuid.UUID | None = None,
) -> tuple[TokenPairResponse, RefreshToken]:
    settings = get_settings()
    access_token, expires_in = create_access_token(
        user_id=user.id,
        is_superuser=user.is_superuser,
        settings=settings,
    )
    raw_refresh = generate_opaque_token(48)
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw_refresh),
        family_id=family_id or uuid.uuid4(),
        expires_at=utc_now() + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS),
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    db.add(refresh_row)
    await db.flush()
    return (
        TokenPairResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=expires_in,
        ),
        refresh_row,
    )


async def _ensure_free_plan(db: AsyncSession) -> SubscriptionPlan:
    plan = await db.scalar(
        select(SubscriptionPlan).where(SubscriptionPlan.tier == SubscriptionTier.FREE)
    )
    if plan is not None:
        return plan
    plan = SubscriptionPlan(
        tier=SubscriptionTier.FREE,
        name="Free",
        description="Starter plan for single-location venues.",
        price=Decimal("0.00"),
        yearly_price=Decimal("0.00"),
        billing_interval=BillingInterval.MONTHLY,
        maximum_stores=1,
        maximum_employees=3,
        maximum_monthly_tickets=500,
        features=[
            "1 store location",
            "Permanent store QR code",
            "Up to 500 queue tickets / month",
            "Live queue dashboard & customer tracking",
        ],
        is_active=True,
    )
    db.add(plan)
    await db.flush()
    return plan


async def _unique_slug(db: AsyncSession, name: str) -> str:
    base = slugify(name)[:140]
    candidate = base
    suffix = 1
    while await db.scalar(select(Business.id).where(Business.slug == candidate)) is not None:
        suffix += 1
        candidate = f"{base}-{suffix}"
    return candidate


async def register_user(
    db: AsyncSession,
    payload: RegisterRequest,
    ctx: RequestContext,
) -> AuthResponse:
    platform_cfg = await db.scalar(select(PlatformSettings).limit(1))
    if platform_cfg is not None and not platform_cfg.allow_self_registration:
        raise ForbiddenError("Self-registration is currently disabled by platform administrators.")

    normalized_email = payload.email.strip().lower()
    existing = await db.scalar(select(User.id).where(User.email == normalized_email))
    if existing is not None:
        raise ConflictError(
            "An account with this email already exists.", code="EMAIL_ALREADY_REGISTERED"
        )

    now = utc_now()
    user = User(
        full_name=payload.full_name.strip(),
        email=normalized_email,
        phone_number=payload.phone_number.strip() if payload.phone_number else None,
        hashed_password=hash_password(payload.password),
        is_active=True,
        is_verified=False,
        is_superuser=False,
        last_login_at=now,
    )
    db.add(user)
    await db.flush()

    raw_verify_token = generate_opaque_token(32)
    verify_token = AuthToken(
        user_id=user.id,
        purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
        token_hash=hash_token(raw_verify_token),
        expires_at=now + timedelta(hours=24),
    )
    db.add(verify_token)

    onboarding: dict[str, str] | None = None
    settings = get_settings()

    if payload.business_name:
        biz_name = payload.business_name.strip()
        initials = "".join(part[0].upper() for part in biz_name.split()[:2] if part) or "QM"
        business = Business(
            name=biz_name,
            slug=await _unique_slug(db, biz_name),
            logo_text=initials[:4],
            brand_color="#2563eb",
            email=normalized_email,
            phone_number=user.phone_number,
            address=payload.business_address,
            industry=payload.business_industry or "Restaurant & Café",
            status=BusinessStatus.ACTIVE,
        )
        db.add(business)
        await db.flush()

        db.add(
            BusinessMember(
                business_id=business.id,
                user_id=user.id,
                role=BusinessRole.BUSINESS_OWNER,
                status=MembershipStatus.ACTIVE,
            )
        )

        free_plan = await _ensure_free_plan(db)
        db.add(
            BusinessSubscription(
                business_id=business.id,
                subscription_plan_id=free_plan.id,
                status=SubscriptionStatus.TRIALING,
                billing_interval=BillingInterval.MONTHLY,
                starts_at=now,
                expires_at=now + timedelta(days=30),
            )
        )

        store = Store(
            business_id=business.id,
            name=f"{biz_name} — Flagship",
            store_code=f"{initials[:3]}01",
            address=payload.business_address,
            phone_number=user.phone_number,
            email=normalized_email,
            timezone=payload.timezone or "UTC",
            opening_hours=default_opening_hours(),
            status=StoreStatus.OPEN,
        )
        db.add(store)
        await db.flush()

        db.add(
            StoreMember(
                store_id=store.id,
                user_id=user.id,
                role=StoreRole.STORE_MANAGER,
                status=MembershipStatus.ACTIVE,
            )
        )
        db.add(
            StoreSettings(
                store_id=store.id,
                queue_prefix=initials[0] if initials else "A",
                welcome_message=f"Welcome to {biz_name}! We will notify you when your table is ready.",
            )
        )

        raw_qr_token = generate_opaque_token(24)
        db.add(
            StoreQRCode(
                store_id=store.id,
                token_hash=hash_token(raw_qr_token),
                encrypted_token=encrypt_token(raw_qr_token, settings),
                status=QRCodeStatus.ACTIVE,
            )
        )

        onboarding = {
            "business_id": str(business.id),
            "store_id": str(store.id),
            "qr_public_url": f"{settings.FRONTEND_URL}/join/{raw_qr_token}",
        }

        await record_audit_log(
            db,
            action="BUSINESS_REGISTERED",
            resource_type="Business",
            resource_id=business.id,
            user_id=user.id,
            business_id=business.id,
            store_id=store.id,
            metadata={"business_name": biz_name},
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
    else:
        await record_audit_log(
            db,
            action="USER_REGISTERED",
            resource_type="User",
            resource_id=user.id,
            user_id=user.id,
            metadata={"email": normalized_email},
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )

    tokens, _ = await _issue_token_pair(db, user, ctx)
    await db.commit()
    await db.refresh(user)

    profile = await build_user_profile(db, user)
    if settings.APP_ENV in ("development", "test"):
        onboarding = {**(onboarding or {}), "email_verification_token": raw_verify_token}
    return AuthResponse(user=profile, tokens=tokens, onboarding=onboarding)


async def login_user(
    db: AsyncSession,
    payload: LoginRequest,
    ctx: RequestContext,
) -> AuthResponse:
    settings = get_settings()
    normalized_email = payload.email.strip().lower()

    await rate_limiter.check_or_raise(
        key=f"login:{ctx.ip_address}:{normalized_email}",
        limit=settings.AUTH_LOGIN_MAX_ATTEMPTS,
        window_seconds=settings.AUTH_LOGIN_WINDOW_SECONDS,
        message="Too many login attempts. Please wait before trying again.",
    )

    user = await db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not verify_password(payload.password, user.hashed_password):
        logger.warning(
            "Authentication failed",
            extra={"context": {"email": normalized_email, "ip": ctx.ip_address}},
        )
        raise UnauthorizedError("Invalid email or password", code="INVALID_CREDENTIALS")

    if not user.is_active or user.deleted_at is not None:
        raise UnauthorizedError("Account has been deactivated", code="ACCOUNT_DEACTIVATED")

    if password_needs_rehash(user.hashed_password):
        user.hashed_password = hash_password(payload.password)

    user.last_login_at = utc_now()
    tokens, _ = await _issue_token_pair(db, user, ctx)

    await record_audit_log(
        db,
        action="AUTH_LOGIN",
        resource_type="User",
        resource_id=user.id,
        user_id=user.id,
        metadata={"email": normalized_email},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(user)

    profile = await build_user_profile(db, user)
    return AuthResponse(user=profile, tokens=tokens)


async def refresh_session(
    db: AsyncSession,
    payload: RefreshTokenRequest,
    ctx: RequestContext,
) -> TokenPairResponse:
    token_hash = hash_token(payload.refresh_token)
    existing = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    if existing is None:
        raise UnauthorizedError("Invalid refresh token", code="INVALID_REFRESH_TOKEN")

    now = utc_now()
    if existing.revoked_at is not None:
        # Refresh token replay/reuse detected: revoke entire family immediately
        await db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == existing.family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await record_audit_log(
            db,
            action="AUTH_REFRESH_REUSE_DETECTED",
            resource_type="RefreshToken",
            resource_id=existing.family_id,
            user_id=existing.user_id,
            metadata={"family_id": str(existing.family_id)},
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
        )
        await db.commit()
        raise UnauthorizedError(
            "Refresh token has already been used or revoked. Please sign in again.",
            code="REFRESH_TOKEN_REUSED",
        )

    if existing.expires_at <= now:
        existing.revoked_at = now
        await db.commit()
        raise UnauthorizedError("Refresh token has expired", code="REFRESH_TOKEN_EXPIRED")

    user = await db.get(User, existing.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        existing.revoked_at = now
        await db.commit()
        raise UnauthorizedError("User account is inactive", code="ACCOUNT_INACTIVE")

    new_tokens, new_row = await _issue_token_pair(db, user, ctx, family_id=existing.family_id)
    existing.revoked_at = now
    existing.replaced_by_id = new_row.id
    await db.commit()
    return new_tokens


async def logout_user(
    db: AsyncSession,
    user: User,
    payload: LogoutRequest,
    ctx: RequestContext,
) -> None:
    now = utc_now()
    if payload.revoke_all:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    elif payload.refresh_token:
        token_hash = hash_token(payload.refresh_token)
        await db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.token_hash == token_hash,
                RefreshToken.user_id == user.id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
    else:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    await record_audit_log(
        db,
        action="AUTH_LOGOUT",
        resource_type="User",
        resource_id=user.id,
        user_id=user.id,
        metadata={"revoke_all": payload.revoke_all},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()


async def change_password(
    db: AsyncSession,
    user: User,
    payload: ChangePasswordRequest,
    ctx: RequestContext,
) -> None:
    if not verify_password(payload.current_password, user.hashed_password):
        raise BadRequestError("Current password is incorrect", code="INVALID_CURRENT_PASSWORD")
    if payload.current_password == payload.new_password:
        raise BadRequestError(
            "New password must differ from current password", code="SAME_PASSWORD"
        )

    now = utc_now()
    user.hashed_password = hash_password(payload.new_password)
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await record_audit_log(
        db,
        action="AUTH_PASSWORD_CHANGED",
        resource_type="User",
        resource_id=user.id,
        user_id=user.id,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()


async def request_password_reset(
    db: AsyncSession,
    payload: ForgotPasswordRequest,
    ctx: RequestContext,
) -> str | None:
    """Create a password reset token if account exists. Returns raw token only in dev/test."""
    settings = get_settings()
    normalized_email = payload.email.strip().lower()
    user = await db.scalar(
        select(User).where(
            User.email == normalized_email,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    if user is None:
        return None

    now = utc_now()
    # Invalidate previous unused reset tokens for this user
    await db.execute(
        update(AuthToken)
        .where(
            AuthToken.user_id == user.id,
            AuthToken.purpose == AuthTokenPurpose.PASSWORD_RESET,
            AuthToken.used_at.is_(None),
        )
        .values(used_at=now)
    )

    raw_token = generate_opaque_token(32)
    db.add(
        AuthToken(
            user_id=user.id,
            purpose=AuthTokenPurpose.PASSWORD_RESET,
            token_hash=hash_token(raw_token),
            expires_at=now + timedelta(hours=1),
        )
    )
    await record_audit_log(
        db,
        action="AUTH_PASSWORD_RESET_REQUESTED",
        resource_type="User",
        resource_id=user.id,
        user_id=user.id,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    return raw_token if settings.APP_ENV in ("development", "test") else None


async def reset_password(
    db: AsyncSession,
    payload: ResetPasswordRequest,
    ctx: RequestContext,
) -> None:
    now = utc_now()
    token_row = await db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == hash_token(payload.token),
            AuthToken.purpose == AuthTokenPurpose.PASSWORD_RESET,
        )
    )
    if token_row is None or token_row.used_at is not None or token_row.expires_at <= now:
        raise BadRequestError(
            "Password reset token is invalid or has expired", code="INVALID_RESET_TOKEN"
        )

    user = await db.get(User, token_row.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise BadRequestError("Account is not active", code="ACCOUNT_INACTIVE")

    user.hashed_password = hash_password(payload.new_password)
    token_row.used_at = now
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await record_audit_log(
        db,
        action="AUTH_PASSWORD_RESET_COMPLETED",
        resource_type="User",
        resource_id=user.id,
        user_id=user.id,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()


async def verify_email(
    db: AsyncSession,
    payload: VerifyEmailRequest,
    ctx: RequestContext,
) -> None:
    now = utc_now()
    token_row = await db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == hash_token(payload.token),
            AuthToken.purpose == AuthTokenPurpose.EMAIL_VERIFICATION,
        )
    )
    if token_row is None or token_row.used_at is not None or token_row.expires_at <= now:
        raise BadRequestError(
            "Verification token is invalid or has expired", code="INVALID_VERIFICATION_TOKEN"
        )

    user = await db.get(User, token_row.user_id)
    if user is None:
        raise BadRequestError("User account not found")

    user.is_verified = True
    token_row.used_at = now
    await record_audit_log(
        db,
        action="AUTH_EMAIL_VERIFIED",
        resource_type="User",
        resource_id=user.id,
        user_id=user.id,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()


async def update_profile(
    db: AsyncSession,
    user: User,
    payload: UpdateProfileRequest,
) -> UserProfileResponse:
    if payload.full_name is not None:
        user.full_name = payload.full_name.strip()
    if payload.phone_number is not None:
        user.phone_number = payload.phone_number.strip() or None
    if payload.profile_image is not None:
        user.profile_image = payload.profile_image.strip() or None
    await db.commit()
    await db.refresh(user)
    return await build_user_profile(db, user)


async def deactivate_account(
    db: AsyncSession,
    user: User,
    payload: DeactivateAccountRequest,
    ctx: RequestContext,
) -> None:
    if not verify_password(payload.password, user.hashed_password):
        raise BadRequestError("Password verification failed", code="INVALID_PASSWORD")
    now = utc_now()
    user.is_active = False
    user.deleted_at = now
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await record_audit_log(
        db,
        action="ACCOUNT_DEACTIVATED",
        resource_type="User",
        resource_id=user.id,
        user_id=user.id,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
