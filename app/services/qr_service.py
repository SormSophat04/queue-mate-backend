from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import BadRequestError, NotFoundError
from app.core.permissions import Permission
from app.core.security import decrypt_token, encrypt_token, generate_opaque_token, hash_token
from app.db.dependencies import RequestContext, verify_store_access
from app.models.business import Business
from app.models.enums import BusinessStatus, QRCodeStatus, QueueStatus, StoreStatus
from app.models.queue import QueueTicket
from app.models.store import Store, StoreQRCode, StoreSettings
from app.models.user import User
from app.schemas.qr_code import PublicQRResolutionResponse, StoreQRCodeResponse
from app.services.audit_service import record_audit_log
from app.services.wait_time_service import calculate_wait_estimate
from app.utils.time import get_store_local_date, utc_now


def _build_qr_response(qr: StoreQRCode, raw_token: str | None = None) -> StoreQRCodeResponse:
    settings = get_settings()
    token_value = raw_token
    if token_value is None and qr.encrypted_token:
        token_value = decrypt_token(qr.encrypted_token, settings)
    public_url = f"{settings.FRONTEND_URL}/join/{token_value}" if token_value else ""
    return StoreQRCodeResponse(
        id=qr.id,
        store_id=qr.store_id,
        status=qr.status,
        public_url=public_url,
        scans_today=qr.scans_today,
        total_scans=qr.total_scans,
        generated_at=qr.generated_at,
        revoked_at=qr.revoked_at,
        created_at=qr.created_at,
    )


async def _get_live_qr(db: AsyncSession, store_id: uuid.UUID) -> StoreQRCode | None:
    return await db.scalar(
        select(StoreQRCode)
        .where(
            StoreQRCode.store_id == store_id,
            StoreQRCode.status.in_([QRCodeStatus.ACTIVE, QRCodeStatus.PAUSED]),
        )
        .order_by(StoreQRCode.created_at.desc())
        .limit(1)
    )


async def create_or_get_qr_code(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    ctx: RequestContext,
) -> StoreQRCodeResponse:
    access = await verify_store_access(db, user, store_id, Permission.QR_MANAGE)
    existing = await _get_live_qr(db, store_id)
    if existing is not None:
        return _build_qr_response(existing)

    settings = get_settings()
    raw_token = generate_opaque_token(24)
    qr = StoreQRCode(
        store_id=store_id,
        token_hash=hash_token(raw_token),
        encrypted_token=encrypt_token(raw_token, settings),
        status=QRCodeStatus.ACTIVE,
        generated_at=utc_now(),
    )
    db.add(qr)
    await db.flush()
    await record_audit_log(
        db,
        action="QR_CODE_CREATED",
        resource_type="StoreQRCode",
        resource_id=qr.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=store_id,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(qr)
    return _build_qr_response(qr, raw_token)


async def get_store_qr_code(
    db: AsyncSession, user: User, store_id: uuid.UUID
) -> StoreQRCodeResponse:
    await verify_store_access(db, user, store_id, Permission.QR_READ)
    qr = await _get_live_qr(db, store_id)
    if qr is None:
        raise NotFoundError("No active QR code found for this store", code="QR_CODE_NOT_FOUND")
    return _build_qr_response(qr)


async def regenerate_store_qr_code(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    ctx: RequestContext,
) -> StoreQRCodeResponse:
    access = await verify_store_access(db, user, store_id, Permission.QR_MANAGE)
    now = utc_now()
    existing = await _get_live_qr(db, store_id)
    if existing is not None:
        existing.status = QRCodeStatus.REVOKED
        existing.revoked_at = now
        existing.encrypted_token = None
        await db.flush()

    settings = get_settings()
    raw_token = generate_opaque_token(24)
    new_qr = StoreQRCode(
        store_id=store_id,
        token_hash=hash_token(raw_token),
        encrypted_token=encrypt_token(raw_token, settings),
        status=QRCodeStatus.ACTIVE,
        generated_at=now,
    )
    db.add(new_qr)
    await db.flush()
    await record_audit_log(
        db,
        action="QR_CODE_REGENERATED",
        resource_type="StoreQRCode",
        resource_id=new_qr.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=store_id,
        metadata={"previous_qr_id": str(existing.id) if existing else None},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(new_qr)
    return _build_qr_response(new_qr, raw_token)


async def revoke_store_qr_code(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    ctx: RequestContext,
) -> StoreQRCodeResponse:
    access = await verify_store_access(db, user, store_id, Permission.QR_MANAGE)
    existing = await _get_live_qr(db, store_id)
    if existing is None:
        raise NotFoundError("No active QR code to revoke", code="QR_CODE_NOT_FOUND")

    existing.status = QRCodeStatus.REVOKED
    existing.revoked_at = utc_now()
    existing.encrypted_token = None
    await record_audit_log(
        db,
        action="QR_CODE_REVOKED",
        resource_type="StoreQRCode",
        resource_id=existing.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=store_id,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(existing)
    return _build_qr_response(existing)


async def update_qr_status(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    new_status: QRCodeStatus,
    ctx: RequestContext,
) -> StoreQRCodeResponse:
    if new_status == QRCodeStatus.REVOKED:
        return await revoke_store_qr_code(db, user, store_id, ctx)

    access = await verify_store_access(db, user, store_id, Permission.QR_MANAGE)
    existing = await _get_live_qr(db, store_id)
    if existing is None:
        raise NotFoundError(
            "No active or paused QR code found for this store", code="QR_CODE_NOT_FOUND"
        )

    existing.status = new_status
    await record_audit_log(
        db,
        action="QR_CODE_STATUS_UPDATED",
        resource_type="StoreQRCode",
        resource_id=existing.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=store_id,
        metadata={"status": new_status.value},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(existing)
    return _build_qr_response(existing)


async def resolve_public_qr_token(
    db: AsyncSession,
    raw_token: str,
    *,
    increment_scan: bool = True,
) -> tuple[StoreQRCode, Store, Business, StoreSettings | None]:
    token_digest = hash_token(raw_token.strip())
    qr = await db.scalar(select(StoreQRCode).where(StoreQRCode.token_hash == token_digest))
    if qr is None or qr.status == QRCodeStatus.REVOKED:
        raise NotFoundError("QR code is invalid or has been revoked.", code="INVALID_QR_TOKEN")

    store = await db.get(Store, qr.store_id)
    if store is None or store.status == StoreStatus.INACTIVE:
        raise NotFoundError("This store is no longer active.", code="STORE_INACTIVE")

    business = await db.get(Business, store.business_id)
    if business is None or business.status != BusinessStatus.ACTIVE:
        raise BadRequestError(
            "This business is currently not accepting queue check-ins.", code="BUSINESS_INACTIVE"
        )

    settings_row = await db.scalar(select(StoreSettings).where(StoreSettings.store_id == store.id))

    if increment_scan:
        local_today = get_store_local_date(store.timezone)
        if qr.scans_date != local_today:
            qr.scans_today = 1
            qr.scans_date = local_today
        else:
            qr.scans_today += 1
        qr.total_scans += 1
        await db.commit()

    return qr, store, business, settings_row


async def get_public_qr_info(db: AsyncSession, raw_token: str) -> PublicQRResolutionResponse:
    qr, store, business, settings_row = await resolve_public_qr_token(
        db, raw_token, increment_scan=True
    )

    waiting_groups = (
        await db.scalar(
            select(func.count(QueueTicket.id)).where(
                QueueTicket.store_id == store.id,
                QueueTicket.status == QueueStatus.WAITING,
            )
        )
        or 0
    )
    estimate = await calculate_wait_estimate(db, store_id=store.id, party_size=2)

    accepting_queue = (
        qr.status == QRCodeStatus.ACTIVE
        and business.status == BusinessStatus.ACTIVE
        and store.status in (StoreStatus.OPEN, StoreStatus.BUSY)
        and (settings_row.allow_guest_queue if settings_row else True)
    )

    return PublicQRResolutionResponse(
        store_name=store.name,
        store_code=store.store_code,
        store_status=store.status,
        address=store.address,
        city=store.city,
        business_name=business.name,
        brand_color=business.brand_color,
        logo_text=business.logo_text,
        logo_url=business.logo_url,
        accepting_queue=accepting_queue,
        waiting_groups=int(waiting_groups),
        estimated_wait_minutes=estimate.estimated_wait_minutes,
        require_customer_phone=settings_row.require_customer_phone if settings_row else True,
        require_customer_name=settings_row.require_customer_name if settings_row else False,
        allow_guest_queue=settings_row.allow_guest_queue if settings_row else True,
        show_estimated_wait=settings_row.show_estimated_wait if settings_row else True,
        show_groups_ahead=settings_row.show_groups_ahead if settings_row else True,
        welcome_message=(
            settings_row.welcome_message
            if settings_row
            else f"Welcome to {store.name}! Track your live spot in line right here."
        ),
    )
