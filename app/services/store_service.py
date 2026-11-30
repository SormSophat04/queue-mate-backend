from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import ConflictError, ForbiddenError
from app.core.permissions import Permission
from app.core.security import encrypt_token, generate_opaque_token, hash_token
from app.db.dependencies import (
    RequestContext,
    get_accessible_store_ids,
    verify_business_access,
    verify_store_access,
)
from app.models.enums import QRCodeStatus, StoreStatus, TableStatus
from app.models.store import Store, StoreQRCode, StoreSettings
from app.models.table import RestaurantTable
from app.models.user import User
from app.schemas.store import StoreCreate, StoreSettingsUpdate, StoreStatusUpdate, StoreUpdate
from app.services.audit_service import record_audit_log
from app.services.subscription_service import enforce_store_limit
from app.utils.time import default_opening_hours


async def list_stores(
    db: AsyncSession,
    user: User,
    *,
    business_id: uuid.UUID | None = None,
    status: StoreStatus | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Store], int]:
    accessible_ids = await get_accessible_store_ids(db, user)
    if accessible_ids is not None and not accessible_ids:
        return [], 0

    stmt = select(Store)
    count_stmt = select(func.count(Store.id))

    if accessible_ids is not None:
        stmt = stmt.where(Store.id.in_(accessible_ids))
        count_stmt = count_stmt.where(Store.id.in_(accessible_ids))

    if business_id is not None:
        if not user.is_superuser:
            await verify_business_access(db, user, business_id, Permission.STORE_READ)
        stmt = stmt.where(Store.business_id == business_id)
        count_stmt = count_stmt.where(Store.business_id == business_id)

    if status is not None:
        stmt = stmt.where(Store.status == status)
        count_stmt = count_stmt.where(Store.status == status)

    if search:
        pattern = f"%{search.strip()}%"
        cond = (
            Store.name.ilike(pattern) | Store.store_code.ilike(pattern) | Store.city.ilike(pattern)
        )
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = await db.scalar(count_stmt) or 0
    rows = list(
        await db.scalars(
            stmt.order_by(Store.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        )
    )
    return rows, int(total)


async def create_store(
    db: AsyncSession,
    user: User,
    payload: StoreCreate,
    ctx: RequestContext,
) -> Store:
    await verify_business_access(db, user, payload.business_id, Permission.STORE_WRITE)
    await enforce_store_limit(db, payload.business_id)

    normalized_code = payload.store_code.strip().upper()
    dup = await db.scalar(
        select(Store.id).where(
            Store.business_id == payload.business_id,
            Store.store_code == normalized_code,
        )
    )
    if dup is not None:
        raise ConflictError(
            f"Store code '{normalized_code}' already exists in this business.",
            code="STORE_CODE_EXISTS",
        )

    opening_hours = (
        [item.model_dump() for item in payload.opening_hours]
        if payload.opening_hours is not None
        else default_opening_hours()
    )

    store = Store(
        business_id=payload.business_id,
        name=payload.name.strip(),
        store_code=normalized_code,
        address=payload.address,
        city=payload.city,
        phone_number=payload.phone_number,
        email=payload.email.lower() if payload.email else None,
        latitude=payload.latitude,
        longitude=payload.longitude,
        timezone=payload.timezone,
        opening_hours=opening_hours,
        status=StoreStatus.OPEN,
    )
    db.add(store)
    await db.flush()

    prefix = normalized_code[0] if normalized_code and normalized_code[0].isalnum() else "A"
    db.add(
        StoreSettings(
            store_id=store.id,
            queue_prefix=prefix,
            welcome_message=f"Welcome to {store.name}! Track your live spot in line right here.",
        )
    )

    settings = get_settings()
    raw_qr = generate_opaque_token(24)
    db.add(
        StoreQRCode(
            store_id=store.id,
            token_hash=hash_token(raw_qr),
            encrypted_token=encrypt_token(raw_qr, settings),
            status=QRCodeStatus.ACTIVE,
        )
    )

    for idx in range(payload.initial_tables_count):
        db.add(
            RestaurantTable(
                store_id=store.id,
                table_number=f"Table {idx + 1:02d}",
                capacity=2 if idx % 3 == 0 else (4 if idx % 3 == 1 else 6),
                zone="Window" if idx < 2 else "Main Hall",
                status=TableStatus.AVAILABLE,
            )
        )

    await record_audit_log(
        db,
        action="STORE_CREATED",
        resource_type="Store",
        resource_id=store.id,
        user_id=user.id,
        business_id=store.business_id,
        store_id=store.id,
        metadata={
            "name": store.name,
            "store_code": store.store_code,
            "initial_tables": payload.initial_tables_count,
        },
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(store)
    return store


async def get_store(db: AsyncSession, user: User, store_id: uuid.UUID) -> Store:
    access = await verify_store_access(db, user, store_id, Permission.STORE_READ)
    return access.store


async def update_store(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    payload: StoreUpdate,
    ctx: RequestContext,
) -> Store:
    access = await verify_store_access(db, user, store_id, Permission.STORE_SETTINGS_WRITE)
    store = access.store

    update_data = payload.model_dump(exclude_unset=True)
    if "store_code" in update_data and update_data["store_code"] is not None:
        normalized_code = update_data["store_code"].strip().upper()
        dup = await db.scalar(
            select(Store.id).where(
                Store.business_id == store.business_id,
                Store.store_code == normalized_code,
                Store.id != store.id,
            )
        )
        if dup is not None:
            raise ConflictError(f"Store code '{normalized_code}' already exists in this business.")
        update_data["store_code"] = normalized_code

    if "opening_hours" in update_data and update_data["opening_hours"] is not None:
        update_data["opening_hours"] = [
            item.model_dump() if hasattr(item, "model_dump") else item
            for item in update_data["opening_hours"]
        ]

    for field, value in update_data.items():
        if field == "email" and isinstance(value, str):
            value = value.strip().lower()
        setattr(store, field, value)

    await record_audit_log(
        db,
        action="STORE_UPDATED",
        resource_type="Store",
        resource_id=store.id,
        user_id=user.id,
        business_id=store.business_id,
        store_id=store.id,
        metadata={"updated_fields": sorted(update_data.keys())},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(store)
    return store


async def update_store_status(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    payload: StoreStatusUpdate,
    ctx: RequestContext,
) -> Store:
    access = await verify_store_access(db, user, store_id, Permission.STORE_SETTINGS_WRITE)
    store = access.store
    previous = store.status
    store.status = payload.status

    await record_audit_log(
        db,
        action="STORE_STATUS_UPDATED",
        resource_type="Store",
        resource_id=store.id,
        user_id=user.id,
        business_id=store.business_id,
        store_id=store.id,
        metadata={"previous_status": previous.value, "new_status": payload.status.value},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(store)
    return store


async def get_store_settings(db: AsyncSession, user: User, store_id: uuid.UUID) -> StoreSettings:
    access = await verify_store_access(db, user, store_id, Permission.STORE_READ)
    settings_row = await db.scalar(
        select(StoreSettings).where(StoreSettings.store_id == access.store.id)
    )
    if settings_row is None:
        settings_row = StoreSettings(store_id=access.store.id)
        db.add(settings_row)
        await db.commit()
        await db.refresh(settings_row)
    return settings_row


async def update_store_settings(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    payload: StoreSettingsUpdate,
    ctx: RequestContext,
) -> StoreSettings:
    access = await verify_store_access(db, user, store_id, Permission.STORE_SETTINGS_WRITE)
    if not access.store:
        raise ForbiddenError("Store access denied")

    settings_row = await db.scalar(select(StoreSettings).where(StoreSettings.store_id == store_id))
    if settings_row is None:
        settings_row = StoreSettings(store_id=store_id)
        db.add(settings_row)
        await db.flush()

    update_data = payload.model_dump(exclude_unset=True)
    if "queue_prefix" in update_data and update_data["queue_prefix"] is not None:
        update_data["queue_prefix"] = update_data["queue_prefix"].strip().upper()

    for field, value in update_data.items():
        setattr(settings_row, field, value)

    await record_audit_log(
        db,
        action="STORE_SETTINGS_UPDATED",
        resource_type="StoreSettings",
        resource_id=settings_row.id,
        user_id=user.id,
        business_id=access.store.business_id,
        store_id=access.store.id,
        metadata={"updated_fields": sorted(update_data.keys())},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(settings_row)
    return settings_row
