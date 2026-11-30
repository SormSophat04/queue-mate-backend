from __future__ import annotations

from enum import StrEnum


class UserRole(StrEnum):
    SUPER_ADMIN = "SUPER_ADMIN"
    BUSINESS_OWNER = "BUSINESS_OWNER"
    STORE_MANAGER = "STORE_MANAGER"
    CASHIER = "CASHIER"
    CUSTOMER = "CUSTOMER"


class BusinessRole(StrEnum):
    BUSINESS_OWNER = "BUSINESS_OWNER"
    STORE_MANAGER = "STORE_MANAGER"
    CASHIER = "CASHIER"


class StoreRole(StrEnum):
    STORE_MANAGER = "STORE_MANAGER"
    CASHIER = "CASHIER"


class Permission(StrEnum):
    PLATFORM_MANAGE = "platform:manage"
    BUSINESS_READ = "business:read"
    BUSINESS_WRITE = "business:write"
    STORE_READ = "store:read"
    STORE_WRITE = "store:write"
    STORE_SETTINGS_WRITE = "store:settings:write"
    EMPLOYEE_READ = "employee:read"
    EMPLOYEE_WRITE = "employee:write"
    QUEUE_READ = "queue:read"
    QUEUE_OPERATE = "queue:operate"
    TABLE_READ = "table:read"
    TABLE_WRITE = "table:write"
    TABLE_ASSIGN = "table:assign"
    QR_READ = "qr:read"
    QR_MANAGE = "qr:manage"
    NOTIFICATION_READ = "notification:read"
    ANALYTICS_PLATFORM = "analytics:platform"
    ANALYTICS_BUSINESS = "analytics:business"
    ANALYTICS_STORE = "analytics:store"
    SUBSCRIPTION_READ = "subscription:read"
    SUBSCRIPTION_MANAGE = "subscription:manage"
    AUDIT_READ = "audit:read"


ROLE_PERMISSIONS: dict[UserRole, frozenset[Permission]] = {
    UserRole.SUPER_ADMIN: frozenset(Permission),
    UserRole.BUSINESS_OWNER: frozenset(
        {
            Permission.BUSINESS_READ,
            Permission.BUSINESS_WRITE,
            Permission.STORE_READ,
            Permission.STORE_WRITE,
            Permission.STORE_SETTINGS_WRITE,
            Permission.EMPLOYEE_READ,
            Permission.EMPLOYEE_WRITE,
            Permission.QUEUE_READ,
            Permission.QUEUE_OPERATE,
            Permission.TABLE_READ,
            Permission.TABLE_WRITE,
            Permission.TABLE_ASSIGN,
            Permission.QR_READ,
            Permission.QR_MANAGE,
            Permission.NOTIFICATION_READ,
            Permission.ANALYTICS_BUSINESS,
            Permission.ANALYTICS_STORE,
            Permission.SUBSCRIPTION_READ,
            Permission.AUDIT_READ,
        }
    ),
    UserRole.STORE_MANAGER: frozenset(
        {
            Permission.BUSINESS_READ,
            Permission.STORE_READ,
            Permission.STORE_SETTINGS_WRITE,
            Permission.EMPLOYEE_READ,
            Permission.QUEUE_READ,
            Permission.QUEUE_OPERATE,
            Permission.TABLE_READ,
            Permission.TABLE_WRITE,
            Permission.TABLE_ASSIGN,
            Permission.QR_READ,
            Permission.QR_MANAGE,
            Permission.NOTIFICATION_READ,
            Permission.ANALYTICS_STORE,
            Permission.AUDIT_READ,
        }
    ),
    UserRole.CASHIER: frozenset(
        {
            Permission.STORE_READ,
            Permission.QUEUE_READ,
            Permission.QUEUE_OPERATE,
            Permission.TABLE_READ,
            Permission.TABLE_ASSIGN,
            Permission.QR_READ,
            Permission.NOTIFICATION_READ,
            Permission.ANALYTICS_STORE,
        }
    ),
    UserRole.CUSTOMER: frozenset(),
}


def role_has_permission(role: UserRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, frozenset())
