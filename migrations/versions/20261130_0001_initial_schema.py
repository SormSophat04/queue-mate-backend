"""Initial QueueMate schema

Revision ID: 20261130_0001
Revises: None
Create Date: 2026-11-30 14:45:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261130_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. users
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("phone_number", sa.String(length=32), nullable=True),
        sa.Column("hashed_password", sa.String(length=255), nullable=False),
        sa.Column("profile_image", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_superuser", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    # 2. refresh_tokens
    op.create_table(
        "refresh_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("family_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("replaced_by_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_refresh_tokens_token_hash", "refresh_tokens", ["token_hash"], unique=True)
    op.create_index("ix_refresh_tokens_user_active", "refresh_tokens", ["user_id", "revoked_at"])
    op.create_index("ix_refresh_tokens_family", "refresh_tokens", ["family_id"])

    # 3. auth_tokens
    op.create_table(
        "auth_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_auth_tokens_token_hash", "auth_tokens", ["token_hash"], unique=True)
    op.create_index("ix_auth_tokens_user_purpose", "auth_tokens", ["user_id", "purpose"])

    # 4. businesses
    op.create_table(
        "businesses",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=180), nullable=False),
        sa.Column("logo_url", sa.Text(), nullable=True),
        sa.Column("logo_text", sa.String(length=8), server_default=sa.text("'QM'"), nullable=False),
        sa.Column(
            "brand_color", sa.String(length=16), server_default=sa.text("'#2563eb'"), nullable=False
        ),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("phone_number", sa.String(length=32), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column(
            "industry",
            sa.String(length=120),
            server_default=sa.text("'Restaurant & Café'"),
            nullable=False,
        ),
        sa.Column(
            "language", sa.String(length=16), server_default=sa.text("'en-US'"), nullable=False
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("notification_prefs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status", sa.String(length=24), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_businesses_slug", "businesses", ["slug"], unique=True)
    op.create_index("ix_businesses_status", "businesses", ["status"])

    # 5. business_members
    op.create_table(
        "business_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "business_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=24), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        sa.Column(
            "joined_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("business_id", "user_id", name="uq_business_members_business_user"),
    )
    op.create_index("ix_business_members_business_id", "business_members", ["business_id"])
    op.create_index("ix_business_members_user_id", "business_members", ["user_id"])

    # 6. stores
    op.create_table(
        "stores",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "business_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("store_code", sa.String(length=32), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("phone_number", sa.String(length=32), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column(
            "timezone", sa.String(length=64), server_default=sa.text("'UTC'"), nullable=False
        ),
        sa.Column("opening_hours", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'OPEN'"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("business_id", "store_code", name="uq_stores_business_code"),
    )
    op.create_index("ix_stores_business_id", "stores", ["business_id"])
    op.create_index("ix_stores_business_status", "stores", ["business_id", "status"])

    # 7. store_members
    op.create_table(
        "store_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=24), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        sa.Column(
            "assigned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("store_id", "user_id", name="uq_store_members_store_user"),
    )
    op.create_index("ix_store_members_store_id", "store_members", ["store_id"])
    op.create_index("ix_store_members_user_id", "store_members", ["user_id"])

    # 8. store_settings
    op.create_table(
        "store_settings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("maximum_queue_size", sa.Integer(), server_default=sa.text("50"), nullable=False),
        sa.Column(
            "default_estimated_wait_minutes",
            sa.Integer(),
            server_default=sa.text("5"),
            nullable=False,
        ),
        sa.Column(
            "allow_customer_cancellation",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "require_customer_phone", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "require_customer_name", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "allow_guest_queue", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "notification_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("notify_on_join", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("sound_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "queue_prefix", sa.String(length=8), server_default=sa.text("'A'"), nullable=False
        ),
        sa.Column(
            "queue_reset_policy",
            sa.String(length=16),
            server_default=sa.text("'DAILY'"),
            nullable=False,
        ),
        sa.Column(
            "auto_expire_minutes", sa.Integer(), server_default=sa.text("15"), nullable=False
        ),
        sa.Column("auto_recall_minutes", sa.Integer(), server_default=sa.text("5"), nullable=False),
        sa.Column(
            "show_estimated_wait", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "show_groups_ahead", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "welcome_message",
            sa.Text(),
            server_default=sa.text("'Welcome! Track your live spot in line right here.'"),
            nullable=False,
        ),
        sa.Column(
            "ready_message",
            sa.Text(),
            server_default=sa.text("'Your table is ready—please check in with the host desk.'"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("store_id", name="uq_store_settings_store_id"),
        sa.CheckConstraint(
            "maximum_queue_size > 0", name="ck_store_settings_max_queue_size_positive"
        ),
        sa.CheckConstraint(
            "default_estimated_wait_minutes > 0", name="ck_store_settings_default_wait_positive"
        ),
        sa.CheckConstraint(
            "auto_expire_minutes > 0", name="ck_store_settings_auto_expire_positive"
        ),
        sa.CheckConstraint(
            "auto_recall_minutes > 0", name="ck_store_settings_auto_recall_positive"
        ),
    )

    # 9. store_qr_codes
    op.create_table(
        "store_qr_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("encrypted_token", sa.Text(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        sa.Column("scans_today", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_scans", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("scans_date", sa.Date(), nullable=True),
        sa.Column(
            "generated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_store_qr_codes_store_id", "store_qr_codes", ["store_id"])
    op.create_index("ix_store_qr_codes_token_hash", "store_qr_codes", ["token_hash"], unique=True)
    op.create_index(
        "uq_store_qr_codes_one_live_per_store",
        "store_qr_codes",
        ["store_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('ACTIVE', 'PAUSED')"),
    )

    # 10. restaurant_tables
    op.create_table(
        "restaurant_tables",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("table_number", sa.String(length=40), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column(
            "zone", sa.String(length=80), server_default=sa.text("'Main Hall'"), nullable=False
        ),
        sa.Column(
            "status", sa.String(length=24), server_default=sa.text("'AVAILABLE'"), nullable=False
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("store_id", "table_number", name="uq_restaurant_tables_store_number"),
        sa.CheckConstraint("capacity > 0", name="ck_restaurant_tables_table_capacity_positive"),
    )
    op.create_index(
        "ix_restaurant_tables_store_status", "restaurant_tables", ["store_id", "status"]
    )

    # 11. queue_counters
    op.create_table(
        "queue_counters",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("queue_date", sa.Date(), nullable=False),
        sa.Column("prefix", sa.String(length=8), nullable=False),
        sa.Column("last_number", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "store_id", "queue_date", "prefix", name="uq_queue_counters_store_date_prefix"
        ),
        sa.CheckConstraint("last_number >= 0", name="ck_queue_counters_last_number_non_negative"),
    )

    # 12. queue_tickets
    op.create_table(
        "queue_tickets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("queue_date", sa.Date(), nullable=False),
        sa.Column("queue_number", sa.String(length=16), nullable=False),
        sa.Column("customer_name", sa.String(length=120), nullable=True),
        sa.Column("customer_phone", sa.String(length=32), nullable=True),
        sa.Column(
            "country_code", sa.String(length=8), server_default=sa.text("'+1'"), nullable=False
        ),
        sa.Column("party_size", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("tracking_token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'WAITING'"), nullable=False
        ),
        sa.Column(
            "customer_acknowledged", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "joined_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "estimated_wait_minutes", sa.Integer(), server_default=sa.text("5"), nullable=False
        ),
        sa.Column(
            "notification_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "store_id", "queue_date", "queue_number", name="uq_queue_tickets_store_date_number"
        ),
        sa.CheckConstraint("party_size > 0", name="ck_queue_tickets_party_size_positive"),
        sa.CheckConstraint(
            "estimated_wait_minutes >= 0", name="ck_queue_tickets_estimated_wait_non_negative"
        ),
        sa.CheckConstraint(
            "notification_attempts >= 0", name="ck_queue_tickets_notification_attempts_non_negative"
        ),
    )
    op.create_index(
        "ix_queue_tickets_tracking_token_hash",
        "queue_tickets",
        ["tracking_token_hash"],
        unique=True,
    )
    op.create_index(
        "ix_queue_tickets_store_status_joined", "queue_tickets", ["store_id", "status", "joined_at"]
    )
    op.create_index("ix_queue_tickets_store_date", "queue_tickets", ["store_id", "queue_date"])
    op.create_index("ix_queue_tickets_status_notified", "queue_tickets", ["status", "notified_at"])

    # 13. queue_events
    op.create_table(
        "queue_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "queue_ticket_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("queue_tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("previous_status", sa.String(length=16), nullable=True),
        sa.Column("new_status", sa.String(length=16), nullable=False),
        sa.Column(
            "performed_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor_name", sa.String(length=120), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_queue_events_ticket_created", "queue_events", ["queue_ticket_id", "created_at"]
    )

    # 14. table_assignments
    op.create_table(
        "table_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "table_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("restaurant_tables.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "queue_ticket_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("queue_tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "assigned_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "assigned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
    )
    op.create_index("ix_table_assignments_table_id", "table_assignments", ["table_id"])
    op.create_index("ix_table_assignments_ticket_id", "table_assignments", ["queue_ticket_id"])
    op.create_index(
        "uq_table_assignments_active_table",
        "table_assignments",
        ["table_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "uq_table_assignments_active_ticket",
        "table_assignments",
        ["queue_ticket_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    # 15. push_subscriptions
    op.create_table(
        "push_subscriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh", sa.String(length=255), nullable=False),
        sa.Column("auth", sa.String(length=255), nullable=False),
        sa.Column("expiration_time", sa.BigInteger(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("endpoint", name="uq_push_subscriptions_endpoint"),
    )

    # 16. ticket_push_subscriptions
    op.create_table(
        "ticket_push_subscriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "queue_ticket_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("queue_tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "push_subscription_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("push_subscriptions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sound_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "queue_ticket_id", "push_subscription_id", name="uq_ticket_push_sub_pair"
        ),
    )
    op.create_index("ix_ticket_push_sub_ticket", "ticket_push_subscriptions", ["queue_ticket_id"])

    # 17. notifications
    op.create_table(
        "notifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "queue_ticket_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("queue_tickets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("notification_type", sa.String(length=24), nullable=False),
        sa.Column(
            "channel", sa.String(length=16), server_default=sa.text("'WEB_PUSH'"), nullable=False
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "delivery_status",
            sa.String(length=16),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_notifications_store_created", "notifications", ["store_id", "created_at"])
    op.create_index("ix_notifications_ticket_id", "notifications", ["queue_ticket_id"])

    # 18. subscription_plans
    op.create_table(
        "subscription_plans",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tier", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("yearly_price", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column(
            "billing_interval",
            sa.String(length=16),
            server_default=sa.text("'MONTHLY'"),
            nullable=False,
        ),
        sa.Column("maximum_stores", sa.Integer(), nullable=False),
        sa.Column("maximum_employees", sa.Integer(), nullable=False),
        sa.Column("maximum_monthly_tickets", sa.Integer(), nullable=False),
        sa.Column("features", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_popular", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("tier", name="uq_subscription_plans_tier"),
        sa.UniqueConstraint("name", name="uq_subscription_plans_name"),
        sa.CheckConstraint("price >= 0", name="ck_subscription_plans_plan_price_non_negative"),
        sa.CheckConstraint(
            "yearly_price >= 0", name="ck_subscription_plans_plan_yearly_price_non_negative"
        ),
        sa.CheckConstraint(
            "maximum_stores >= 1", name="ck_subscription_plans_plan_max_stores_positive"
        ),
        sa.CheckConstraint(
            "maximum_employees >= 1", name="ck_subscription_plans_plan_max_employees_positive"
        ),
        sa.CheckConstraint(
            "maximum_monthly_tickets >= 1", name="ck_subscription_plans_plan_max_tickets_positive"
        ),
    )

    # 19. business_subscriptions
    op.create_table(
        "business_subscriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "business_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "subscription_plan_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subscription_plans.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "status", sa.String(length=24), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        sa.Column(
            "billing_interval",
            sa.String(length=16),
            server_default=sa.text("'MONTHLY'"),
            nullable=False,
        ),
        sa.Column(
            "starts_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_business_subscriptions_business_status",
        "business_subscriptions",
        ["business_id", "status"],
    )

    # 20. audit_logs
    op.create_table(
        "audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "business_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("businesses.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("resource_type", sa.String(length=80), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_audit_logs_business_created", "audit_logs", ["business_id", "created_at"])
    op.create_index("ix_audit_logs_store_created", "audit_logs", ["store_id", "created_at"])
    op.create_index("ix_audit_logs_user_created", "audit_logs", ["user_id", "created_at"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])

    # 21. platform_settings
    op.create_table(
        "platform_settings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "platform_name",
            sa.String(length=120),
            server_default=sa.text("'QueueMate'"),
            nullable=False,
        ),
        sa.Column(
            "support_email",
            sa.String(length=255),
            server_default=sa.text("'support@queuemate.app'"),
            nullable=False,
        ),
        sa.Column(
            "default_domain",
            sa.String(length=255),
            server_default=sa.text("'https://queuemate.app'"),
            nullable=False,
        ),
        sa.Column(
            "allow_self_registration", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "maintenance_mode", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "email_alerts_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "slack_alerts_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("retention_days", sa.Integer(), server_default=sa.text("90"), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("platform_settings")
    op.drop_table("audit_logs")
    op.drop_table("business_subscriptions")
    op.drop_table("subscription_plans")
    op.drop_table("notifications")
    op.drop_table("ticket_push_subscriptions")
    op.drop_table("push_subscriptions")
    op.drop_table("table_assignments")
    op.drop_table("queue_events")
    op.drop_table("queue_tickets")
    op.drop_table("queue_counters")
    op.drop_table("restaurant_tables")
    op.drop_table("store_qr_codes")
    op.drop_table("store_settings")
    op.drop_table("store_members")
    op.drop_table("stores")
    op.drop_table("business_members")
    op.drop_table("businesses")
    op.drop_table("auth_tokens")
    op.drop_table("refresh_tokens")
    op.drop_table("users")
