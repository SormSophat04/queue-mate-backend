from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenError, NotFoundError, UnauthorizedError
from app.core.permissions import BusinessRole, Permission, UserRole, role_has_permission
from app.core.rate_limit import get_client_ip
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.business import Business, BusinessMember
from app.models.enums import MembershipStatus
from app.models.store import Store, StoreMember
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(slots=True)
class RequestContext:
    ip_address: str
    user_agent: str | None


@dataclass(slots=True)
class BusinessAccessContext:
    user: User
    business: Business
    role: UserRole


@dataclass(slots=True)
class StoreAccessContext:
    user: User
    store: Store
    role: UserRole


def get_request_context(request: Request) -> RequestContext:
    return RequestContext(
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Missing or invalid Bearer token", code="MISSING_TOKEN")

    payload = decode_access_token(credentials.credentials)
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (ValueError, KeyError) as exc:
        raise UnauthorizedError("Invalid token subject", code="INVALID_TOKEN") from exc

    stmt = select(User).where(User.id == user_id)
    user = await db.scalar(stmt)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise UnauthorizedError(
            "User account is inactive or no longer exists", code="ACCOUNT_INACTIVE"
        )
    return user


async def require_superuser(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_superuser:
        raise ForbiddenError("Super Admin privileges are required for this operation")
    return current_user


async def resolve_user_primary_role(db: AsyncSession, user: User) -> UserRole:
    if user.is_superuser:
        return UserRole.SUPER_ADMIN
    bm_roles = list(
        await db.scalars(
            select(BusinessMember.role).where(
                BusinessMember.user_id == user.id,
                BusinessMember.status == MembershipStatus.ACTIVE,
            )
        )
    )
    if BusinessRole.BUSINESS_OWNER in bm_roles:
        return UserRole.BUSINESS_OWNER
    if BusinessRole.STORE_MANAGER in bm_roles:
        return UserRole.STORE_MANAGER
    if BusinessRole.CASHIER in bm_roles:
        return UserRole.CASHIER
    return UserRole.CUSTOMER


async def verify_business_access(
    db: AsyncSession,
    user: User,
    business_id: uuid.UUID,
    required_permission: Permission | None = None,
) -> BusinessAccessContext:
    business = await db.get(Business, business_id)
    if business is None:
        if user.is_superuser:
            raise NotFoundError("Business not found", code="BUSINESS_NOT_FOUND")
        raise ForbiddenError("You do not have access to this business")

    if user.is_superuser:
        return BusinessAccessContext(user=user, business=business, role=UserRole.SUPER_ADMIN)

    membership = await db.scalar(
        select(BusinessMember).where(
            BusinessMember.business_id == business_id,
            BusinessMember.user_id == user.id,
            BusinessMember.status == MembershipStatus.ACTIVE,
        )
    )
    if membership is None:
        raise ForbiddenError("You do not have access to this business")

    role = UserRole(membership.role.value)
    if required_permission and not role_has_permission(role, required_permission):
        raise ForbiddenError("Insufficient role permissions for this business operation")

    return BusinessAccessContext(user=user, business=business, role=role)


async def verify_store_access(
    db: AsyncSession,
    user: User,
    store_id: uuid.UUID,
    required_permission: Permission | None = None,
) -> StoreAccessContext:
    store = await db.get(Store, store_id)
    if store is None:
        if user.is_superuser:
            raise NotFoundError("Store not found", code="STORE_NOT_FOUND")
        raise ForbiddenError("You do not have access to this store")

    if user.is_superuser:
        return StoreAccessContext(user=user, store=store, role=UserRole.SUPER_ADMIN)

    bm = await db.scalar(
        select(BusinessMember).where(
            BusinessMember.business_id == store.business_id,
            BusinessMember.user_id == user.id,
            BusinessMember.status == MembershipStatus.ACTIVE,
        )
    )
    if bm is None:
        raise ForbiddenError("You do not have access to this store")

    if bm.role == BusinessRole.BUSINESS_OWNER:
        role = UserRole.BUSINESS_OWNER
    else:
        sm = await db.scalar(
            select(StoreMember).where(
                StoreMember.store_id == store.id,
                StoreMember.user_id == user.id,
                StoreMember.status == MembershipStatus.ACTIVE,
            )
        )
        if sm is None:
            raise ForbiddenError("You are not assigned to this store")
        role = UserRole(sm.role.value)

    if required_permission and not role_has_permission(role, required_permission):
        raise ForbiddenError("Insufficient role permissions for this store operation")

    return StoreAccessContext(user=user, store=store, role=role)


async def get_accessible_business_ids(db: AsyncSession, user: User) -> list[uuid.UUID] | None:
    """Return None for Super Admin (global scope), or authorized business UUIDs."""
    if user.is_superuser:
        return None
    stmt = select(BusinessMember.business_id).where(
        BusinessMember.user_id == user.id,
        BusinessMember.status == MembershipStatus.ACTIVE,
    )
    return list(await db.scalars(stmt))


async def get_accessible_store_ids(db: AsyncSession, user: User) -> list[uuid.UUID] | None:
    """Return None for Super Admin (global scope), or authorized store UUIDs."""
    if user.is_superuser:
        return None

    owner_biz_ids = list(
        await db.scalars(
            select(BusinessMember.business_id).where(
                BusinessMember.user_id == user.id,
                BusinessMember.role == BusinessRole.BUSINESS_OWNER,
                BusinessMember.status == MembershipStatus.ACTIVE,
            )
        )
    )
    store_ids: set[uuid.UUID] = set()
    if owner_biz_ids:
        owner_stores = await db.scalars(
            select(Store.id).where(Store.business_id.in_(owner_biz_ids))
        )
        store_ids.update(owner_stores)

    active_biz_ids = list(
        await db.scalars(
            select(BusinessMember.business_id).where(
                BusinessMember.user_id == user.id,
                BusinessMember.status == MembershipStatus.ACTIVE,
            )
        )
    )
    if active_biz_ids:
        assigned_stores = await db.scalars(
            select(StoreMember.store_id)
            .join(Store, Store.id == StoreMember.store_id)
            .where(
                StoreMember.user_id == user.id,
                StoreMember.status == MembershipStatus.ACTIVE,
                Store.business_id.in_(active_biz_ids),
            )
        )
        store_ids.update(assigned_stores)

    return list(store_ids)
