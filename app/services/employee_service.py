from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.permissions import BusinessRole, Permission, StoreRole
from app.core.security import hash_password
from app.db.dependencies import (
    RequestContext,
    get_accessible_business_ids,
    verify_business_access,
)
from app.models.business import BusinessMember
from app.models.enums import MembershipStatus
from app.models.store import Store, StoreMember
from app.models.user import RefreshToken, User
from app.schemas.employee import (
    AssignStoreRequest,
    EmployeeCreate,
    EmployeeResponse,
    EmployeeStoreAssignmentResponse,
    EmployeeUpdate,
)
from app.services.audit_service import record_audit_log
from app.services.subscription_service import enforce_employee_limit
from app.utils.time import utc_now


async def _hydrate_employees(
    db: AsyncSession,
    rows: Sequence[Any],
) -> list[EmployeeResponse]:
    if not rows:
        return []
    user_ids = list({u.id for _, u in rows})
    business_ids = list({bm.business_id for bm, _ in rows})

    sm_rows = (
        await db.execute(
            select(StoreMember, Store.name, Store.business_id)
            .join(Store, Store.id == StoreMember.store_id)
            .where(
                StoreMember.user_id.in_(user_ids),
                Store.business_id.in_(business_ids),
                StoreMember.status == MembershipStatus.ACTIVE,
            )
        )
    ).all()

    by_pair: dict[tuple[uuid.UUID, uuid.UUID], list[EmployeeStoreAssignmentResponse]] = defaultdict(
        list
    )
    for sm, store_name, biz_id in sm_rows:
        by_pair[(sm.user_id, biz_id)].append(
            EmployeeStoreAssignmentResponse(
                store_id=sm.store_id,
                store_name=store_name,
                role=sm.role,
                status=sm.status,
                assigned_at=sm.assigned_at,
            )
        )

    results: list[EmployeeResponse] = []
    for bm, u in rows:
        results.append(
            EmployeeResponse(
                id=bm.id,
                user_id=u.id,
                business_id=bm.business_id,
                full_name=u.full_name,
                email=u.email,
                phone_number=u.phone_number,
                role=bm.role,
                status=bm.status,
                is_active=u.is_active and bm.status == MembershipStatus.ACTIVE,
                joined_at=bm.joined_at,
                stores=by_pair.get((u.id, bm.business_id), []),
            )
        )
    return results


async def _validate_stores_in_business(
    db: AsyncSession,
    business_id: uuid.UUID,
    store_ids: list[uuid.UUID],
) -> list[Store]:
    if not store_ids:
        return []
    unique_ids = list(dict.fromkeys(store_ids))
    stores = list(
        await db.scalars(
            select(Store).where(Store.id.in_(unique_ids), Store.business_id == business_id)
        )
    )
    if len(stores) != len(unique_ids):
        raise BadRequestError(
            "One or more selected stores do not exist or do not belong to this business.",
            code="INVALID_STORE_ASSIGNMENT",
        )
    return stores


async def list_employees(
    db: AsyncSession,
    user: User,
    *,
    business_id: uuid.UUID | None = None,
    store_id: uuid.UUID | None = None,
    role: BusinessRole | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[EmployeeResponse], int]:
    if business_id is not None:
        await verify_business_access(db, user, business_id, Permission.EMPLOYEE_READ)
        target_biz_ids: list[uuid.UUID] | None = [business_id]
    else:
        target_biz_ids = await get_accessible_business_ids(db, user)
        if target_biz_ids is not None and not target_biz_ids:
            return [], 0

    stmt = select(BusinessMember, User).join(User, User.id == BusinessMember.user_id)
    count_stmt = select(func.count(BusinessMember.id)).join(User, User.id == BusinessMember.user_id)

    if target_biz_ids is not None:
        stmt = stmt.where(BusinessMember.business_id.in_(target_biz_ids))
        count_stmt = count_stmt.where(BusinessMember.business_id.in_(target_biz_ids))

    if store_id is not None:
        subq = select(StoreMember.user_id).where(
            StoreMember.store_id == store_id,
            StoreMember.status == MembershipStatus.ACTIVE,
        )
        stmt = stmt.where(BusinessMember.user_id.in_(subq))
        count_stmt = count_stmt.where(BusinessMember.user_id.in_(subq))

    if role is not None:
        stmt = stmt.where(BusinessMember.role == role)
        count_stmt = count_stmt.where(BusinessMember.role == role)

    if search:
        pattern = f"%{search.strip()}%"
        cond = User.full_name.ilike(pattern) | User.email.ilike(pattern)
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = await db.scalar(count_stmt) or 0
    rows = list(
        (
            await db.execute(
                stmt.order_by(BusinessMember.joined_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
    )
    return await _hydrate_employees(db, rows), int(total)


async def create_employee(
    db: AsyncSession,
    actor: User,
    payload: EmployeeCreate,
    ctx: RequestContext,
) -> EmployeeResponse:
    await verify_business_access(db, actor, payload.business_id, Permission.EMPLOYEE_WRITE)
    await enforce_employee_limit(db, payload.business_id)
    stores = await _validate_stores_in_business(db, payload.business_id, payload.store_ids)

    normalized_email = payload.email.strip().lower()
    existing_user = await db.scalar(select(User).where(User.email == normalized_email))
    if existing_user is not None:
        existing_bm = await db.scalar(
            select(BusinessMember).where(
                BusinessMember.business_id == payload.business_id,
                BusinessMember.user_id == existing_user.id,
            )
        )
        if existing_bm is not None:
            raise ConflictError(
                "This user is already a member of this business.", code="EMPLOYEE_ALREADY_EXISTS"
            )
        employee_user = existing_user
    else:
        employee_user = User(
            full_name=payload.full_name.strip(),
            email=normalized_email,
            phone_number=payload.phone_number.strip() if payload.phone_number else None,
            hashed_password=hash_password(payload.password),
            is_active=True,
            is_verified=True,
            is_superuser=False,
        )
        db.add(employee_user)
        await db.flush()

    bm = BusinessMember(
        business_id=payload.business_id,
        user_id=employee_user.id,
        role=BusinessRole(payload.role.value),
        status=MembershipStatus.ACTIVE,
    )
    db.add(bm)

    for st in stores:
        db.add(
            StoreMember(
                store_id=st.id,
                user_id=employee_user.id,
                role=payload.role,
                status=MembershipStatus.ACTIVE,
            )
        )

    await db.flush()
    await record_audit_log(
        db,
        action="EMPLOYEE_CREATED",
        resource_type="BusinessMember",
        resource_id=bm.id,
        user_id=actor.id,
        business_id=payload.business_id,
        metadata={
            "email": normalized_email,
            "role": payload.role.value,
            "store_count": len(stores),
        },
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(bm)
    await db.refresh(employee_user)
    hydrated = await _hydrate_employees(db, [(bm, employee_user)])
    return hydrated[0]


async def _load_employee_membership(
    db: AsyncSession, employee_id: uuid.UUID
) -> tuple[BusinessMember, User]:
    row = (
        await db.execute(
            select(BusinessMember, User)
            .join(User, User.id == BusinessMember.user_id)
            .where(BusinessMember.id == employee_id)
        )
    ).first()
    if row is None:
        raise NotFoundError("Employee not found", code="EMPLOYEE_NOT_FOUND")
    return row[0], row[1]


async def get_employee(db: AsyncSession, actor: User, employee_id: uuid.UUID) -> EmployeeResponse:
    bm, emp_user = await _load_employee_membership(db, employee_id)
    await verify_business_access(db, actor, bm.business_id, Permission.EMPLOYEE_READ)
    hydrated = await _hydrate_employees(db, [(bm, emp_user)])
    return hydrated[0]


async def update_employee(
    db: AsyncSession,
    actor: User,
    employee_id: uuid.UUID,
    payload: EmployeeUpdate,
    ctx: RequestContext,
) -> EmployeeResponse:
    bm, emp_user = await _load_employee_membership(db, employee_id)
    await verify_business_access(db, actor, bm.business_id, Permission.EMPLOYEE_WRITE)

    if (
        bm.role == BusinessRole.BUSINESS_OWNER
        and not actor.is_superuser
        and payload.role is not None
    ):
        raise ForbiddenError("Cannot downgrade a Business Owner role via employee update.")

    if payload.full_name is not None:
        emp_user.full_name = payload.full_name.strip()
    if payload.phone_number is not None:
        emp_user.phone_number = payload.phone_number.strip() or None
    if payload.role is not None:
        bm.role = BusinessRole(payload.role.value)
    if payload.status is not None:
        bm.status = payload.status

    if payload.store_ids is not None:
        stores = await _validate_stores_in_business(db, bm.business_id, payload.store_ids)
        target_ids = {s.id for s in stores}
        biz_store_ids = list(
            await db.scalars(select(Store.id).where(Store.business_id == bm.business_id))
        )
        existing_sms = list(
            await db.scalars(
                select(StoreMember).where(
                    StoreMember.user_id == emp_user.id,
                    StoreMember.store_id.in_(biz_store_ids),
                )
            )
        )
        existing_by_store = {sm.store_id: sm for sm in existing_sms}
        effective_store_role = payload.role or (
            StoreRole.STORE_MANAGER if bm.role == BusinessRole.STORE_MANAGER else StoreRole.CASHIER
        )

        for sid, sm in existing_by_store.items():
            if sid in target_ids:
                sm.status = MembershipStatus.ACTIVE
                sm.role = effective_store_role
            else:
                sm.status = MembershipStatus.INACTIVE

        for sid in target_ids:
            if sid not in existing_by_store:
                db.add(
                    StoreMember(
                        store_id=sid,
                        user_id=emp_user.id,
                        role=effective_store_role,
                        status=MembershipStatus.ACTIVE,
                    )
                )

    await record_audit_log(
        db,
        action="EMPLOYEE_UPDATED",
        resource_type="BusinessMember",
        resource_id=bm.id,
        user_id=actor.id,
        business_id=bm.business_id,
        metadata={
            "employee_user_id": str(emp_user.id),
            "role": bm.role.value,
            "status": bm.status.value,
        },
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    await db.refresh(bm)
    await db.refresh(emp_user)
    hydrated = await _hydrate_employees(db, [(bm, emp_user)])
    return hydrated[0]


async def delete_employee(
    db: AsyncSession,
    actor: User,
    employee_id: uuid.UUID,
    ctx: RequestContext,
) -> None:
    bm, emp_user = await _load_employee_membership(db, employee_id)
    await verify_business_access(db, actor, bm.business_id, Permission.EMPLOYEE_WRITE)

    if bm.role == BusinessRole.BUSINESS_OWNER:
        raise ForbiddenError("Business owner membership cannot be removed via employee deletion.")

    bm.status = MembershipStatus.INACTIVE
    biz_store_ids = list(
        await db.scalars(select(Store.id).where(Store.business_id == bm.business_id))
    )
    if biz_store_ids:
        await db.execute(
            update(StoreMember)
            .where(StoreMember.user_id == emp_user.id, StoreMember.store_id.in_(biz_store_ids))
            .values(status=MembershipStatus.INACTIVE)
        )

    other_active = (
        await db.scalar(
            select(func.count(BusinessMember.id)).where(
                BusinessMember.user_id == emp_user.id,
                BusinessMember.status == MembershipStatus.ACTIVE,
                BusinessMember.id != bm.id,
            )
        )
        or 0
    )
    if other_active == 0 and not emp_user.is_superuser:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == emp_user.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=utc_now())
        )

    await record_audit_log(
        db,
        action="EMPLOYEE_REMOVED",
        resource_type="BusinessMember",
        resource_id=bm.id,
        user_id=actor.id,
        business_id=bm.business_id,
        metadata={"employee_user_id": str(emp_user.id)},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()


async def assign_employee_to_store(
    db: AsyncSession,
    actor: User,
    employee_id: uuid.UUID,
    payload: AssignStoreRequest,
    ctx: RequestContext,
) -> EmployeeResponse:
    bm, emp_user = await _load_employee_membership(db, employee_id)
    await verify_business_access(db, actor, bm.business_id, Permission.EMPLOYEE_WRITE)

    store = await db.get(Store, payload.store_id)
    if store is None or store.business_id != bm.business_id:
        raise ForbiddenError("Target store does not belong to this employee's business.")

    existing = await db.scalar(
        select(StoreMember).where(
            StoreMember.store_id == store.id,
            StoreMember.user_id == emp_user.id,
        )
    )
    if existing is not None:
        existing.role = payload.role
        existing.status = MembershipStatus.ACTIVE
    else:
        db.add(
            StoreMember(
                store_id=store.id,
                user_id=emp_user.id,
                role=payload.role,
                status=MembershipStatus.ACTIVE,
            )
        )

    await record_audit_log(
        db,
        action="EMPLOYEE_ASSIGNED_STORE",
        resource_type="StoreMember",
        resource_id=store.id,
        user_id=actor.id,
        business_id=bm.business_id,
        store_id=store.id,
        metadata={"employee_user_id": str(emp_user.id), "role": payload.role.value},
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    await db.commit()
    hydrated = await _hydrate_employees(db, [(bm, emp_user)])
    return hydrated[0]
