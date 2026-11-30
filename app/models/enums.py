from __future__ import annotations

from enum import StrEnum


class BusinessStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    PENDING = "PENDING"


class MembershipStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    INVITED = "INVITED"


class StoreStatus(StrEnum):
    OPEN = "OPEN"
    BUSY = "BUSY"
    PAUSED = "PAUSED"
    CLOSED = "CLOSED"
    INACTIVE = "INACTIVE"


class QRCodeStatus(StrEnum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    REVOKED = "REVOKED"


class TableStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    OCCUPIED = "OCCUPIED"
    RESERVED_FOR_QUEUE = "RESERVED_FOR_QUEUE"
    INACTIVE = "INACTIVE"


class TableAssignmentStatus(StrEnum):
    ACTIVE = "ACTIVE"
    RELEASED = "RELEASED"


class QueueStatus(StrEnum):
    WAITING = "WAITING"
    NOTIFIED = "NOTIFIED"
    SEATED = "SEATED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class QueueEventType(StrEnum):
    JOINED = "JOINED"
    NOTIFIED = "NOTIFIED"
    RECALLED = "RECALLED"
    REQUEUED = "REQUEUED"
    SEATED = "SEATED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    TABLE_ASSIGNED = "TABLE_ASSIGNED"
    ACKNOWLEDGED = "ACKNOWLEDGED"


class QueueResetPolicy(StrEnum):
    DAILY = "DAILY"
    NEVER = "NEVER"


class NotificationType(StrEnum):
    QUEUE_JOINED = "QUEUE_JOINED"
    TABLE_READY = "TABLE_READY"
    RECALL = "RECALL"
    QUEUE_CANCELLED = "QUEUE_CANCELLED"
    QUEUE_SKIPPED = "QUEUE_SKIPPED"
    QUEUE_UPDATE = "QUEUE_UPDATE"


class NotificationChannel(StrEnum):
    WEB_PUSH = "WEB_PUSH"
    IN_APP = "IN_APP"


class NotificationDeliveryStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"


class SubscriptionTier(StrEnum):
    FREE = "FREE"
    PRO = "PRO"
    ENTERPRISE = "ENTERPRISE"


class BillingInterval(StrEnum):
    MONTHLY = "MONTHLY"
    YEARLY = "YEARLY"


class SubscriptionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    TRIALING = "TRIALING"
    PAST_DUE = "PAST_DUE"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class AuthTokenPurpose(StrEnum):
    EMAIL_VERIFICATION = "EMAIL_VERIFICATION"
    PASSWORD_RESET = "PASSWORD_RESET"  # noqa: S105
