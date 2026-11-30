from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.permissions import BusinessRole, Permission, UserRole, role_has_permission
from app.db.dependencies import (
    get_accessible_store_ids,
    get_current_user,
    resolve_user_primary_role,
    verify_business_access,
    verify_store_access,
)
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.business import BusinessMember
from app.models.enums import MembershipStatus
from app.models.user import User
from app.schemas.analytics import AuditLogResponse
from app.schemas.common import APIResponse, make_pagination_meta, ok

router = APIRouter(prefix="/audit-logs", tags=["Audit Logs"])


@router.get("", response_model=APIResponse[list[AuditLogResponse]])
async def list_audit_logs(
    business_id: uuid.UUID | None = Query(default=None),
    store_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None, max_length=100),
    resource_type: str | None = Query(default=None, max_length=80),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    primary_role = await resolve_user_primary_role(db, current_user)
    if not role_has_permission(primary_role, Permission.AUDIT_READ):
        raise ForbiddenError("You do not have permission to view audit logs")

    stmt = select(AuditLog, User.full_name, User.email).outerjoin(User, User.id == AuditLog.user_id)
    count_stmt = select(func.count(AuditLog.id))

    if not current_user.is_superuser:
        if primary_role == UserRole.BUSINESS_OWNER:
            owner_biz_ids = list(
                await db.scalars(
                    select(BusinessMember.business_id).where(
                        BusinessMember.user_id == current_user.id,
                        BusinessMember.role == BusinessRole.BUSINESS_OWNER,
                        BusinessMember.status == MembershipStatus.ACTIVE,
                    )
                )
            )
            if not owner_biz_ids:
                return ok([], meta=make_pagination_meta(page, page_size, 0))
            stmt = stmt.where(AuditLog.business_id.in_(owner_biz_ids))
            count_stmt = count_stmt.where(AuditLog.business_id.in_(owner_biz_ids))
        else:
            store_ids = await get_accessible_store_ids(db, current_user) or []
            if not store_ids:
                return ok([], meta=make_pagination_meta(page, page_size, 0))
            stmt = stmt.where(AuditLog.store_id.in_(store_ids))
            count_stmt = count_stmt.where(AuditLog.store_id.in_(store_ids))

    if business_id is not None:
        if not current_user.is_superuser:
            await verify_business_access(db, current_user, business_id, Permission.AUDIT_READ)
        stmt = stmt.where(AuditLog.business_id == business_id)
        count_stmt = count_stmt.where(AuditLog.business_id == business_id)

    if store_id is not None:
        if not current_user.is_superuser:
            await verify_store_access(db, current_user, store_id, Permission.AUDIT_READ)
        stmt = stmt.where(AuditLog.store_id == store_id)
        count_stmt = count_stmt.where(AuditLog.store_id == store_id)

    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"%{action.strip()}%"))
        count_stmt = count_stmt.where(AuditLog.action.ilike(f"%{action.strip()}%"))
    if resource_type:
        stmt = stmt.where(AuditLog.resource_type == resource_type.strip())
        count_stmt = count_stmt.where(AuditLog.resource_type == resource_type.strip())
    if start_date:
        start_dt = datetime.combine(start_date, time.min, tzinfo=UTC)
        stmt = stmt.where(AuditLog.created_at >= start_dt)
        count_stmt = count_stmt.where(AuditLog.created_at >= start_dt)
    if end_date:
        end_dt = datetime.combine(end_date, time.max, tzinfo=UTC)
        stmt = stmt.where(AuditLog.created_at <= end_dt)
        count_stmt = count_stmt.where(AuditLog.created_at <= end_dt)

    total = await db.scalar(count_stmt) or 0
    rows = (
        await db.execute(
            stmt.order_by(AuditLog.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    items = []
    for log_row, full_name, email in rows:
        item = AuditLogResponse.model_validate(log_row)
        item.user_name = full_name
        item.user_email = email
        items.append(item.model_dump(mode="json"))

    return ok(
        items,
        message="Audit logs retrieved",
        meta=make_pagination_meta(page, page_size, int(total)),
    )


@router.get("/{audit_log_id}", response_model=APIResponse[AuditLogResponse])
async def get_audit_log(
    audit_log_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(AuditLog, User.full_name, User.email)
            .outerjoin(User, User.id == AuditLog.user_id)
            .where(AuditLog.id == audit_log_id)
        )
    ).first()
    if row is None:
        raise NotFoundError("Audit log entry not found", code="AUDIT_LOG_NOT_FOUND")
    log_row, full_name, email = row

    if not current_user.is_superuser:
        if log_row.store_id is not None:
            await verify_store_access(db, current_user, log_row.store_id, Permission.AUDIT_READ)
        elif log_row.business_id is not None:
            await verify_business_access(
                db, current_user, log_row.business_id, Permission.AUDIT_READ
            )
        else:
            raise ForbiddenError("You do not have permission to view platform-level audit logs")

    item = AuditLogResponse.model_validate(log_row)
    item.user_name = full_name
    item.user_email = email
    return ok(item.model_dump(mode="json"), message="Audit log retrieved")
