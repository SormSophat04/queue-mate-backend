# QueueMate Database Design (Neon PostgreSQL)

All 21 tables use **UUID v4 primary keys**, **timezone-aware timestamps (`TIMESTAMPTZ`)**, strict foreign key cascades, domain `CHECK` constraints, and partial unique indexes for concurrency guarantees.

---

## Entity Relationship Overview

```text
PlatformSettings (singleton)
SubscriptionPlan 1──* BusinessSubscription *──1 Business
Business 1──* BusinessMember *──1 User
Business 1──* Store
Store 1──* StoreMember *──1 User
Store 1──1 StoreSettings
Store 1──* StoreQRCode (max 1 live ACTIVE/PAUSED via partial unique index)
Store 1──* RestaurantTable 1──* TableAssignment (max 1 ACTIVE per table)
Store 1──* QueueCounter (atomic per-store/date/prefix sequence)
Store 1──* QueueTicket 1──* QueueEvent
QueueTicket 1──* TableAssignment (max 1 ACTIVE per ticket)
QueueTicket 1──* TicketPushSubscription *──1 PushSubscription
QueueTicket 1──* Notification
User 1──* RefreshToken
User 1──* AuthToken
AuditLog (optional FKs to Business, Store, User with ON DELETE SET NULL)
```

---

## Tables, Constraints & Indexes

### 1. Identity & Session Management

- **`users`**: `id`, `full_name`, `email` (unique, indexed), `phone_number`, `hashed_password` (Argon2id), `profile_image`, `is_active`, `is_verified`, `is_superuser`, `last_login_at`, `deleted_at`, `created_at`, `updated_at`.
- **`refresh_tokens`**: `id`, `user_id` (`CASCADE`), `token_hash` (SHA-256, unique), `family_id` (indexed for replay/reuse revocation), `replaced_by_id`, `expires_at`, `revoked_at`, `ip_address`, `user_agent`, `created_at`. Index: `(user_id, revoked_at)`.
- **`auth_tokens`**: Single-use hashed tokens for `EMAIL_VERIFICATION` and `PASSWORD_RESET`. Unique `token_hash`, index `(user_id, purpose)`.

### 2. Multi-Tenant Business & Store Hierarchy

- **`businesses`**: `id`, `name`, `slug` (unique), `logo_url`, `logo_text`, `brand_color`, `email`, `phone_number`, `address`, `industry`, `language`, `description`, `notification_prefs` (JSONB), `status` (`ACTIVE`/`SUSPENDED`/`PENDING`), `created_at`, `updated_at`.
- **`business_members`**: `id`, `business_id`, `user_id`, `role`, `status`, `joined_at`. Unique `(business_id, user_id)`.
- **`stores`**: `id`, `business_id`, `name`, `store_code`, `address`, `city`, `phone_number`, `email`, `latitude` (`Numeric(9,6)`), `longitude` (`Numeric(9,6)`), `timezone`, `opening_hours` (JSONB), `status`, `created_at`, `updated_at`. Unique `(business_id, store_code)`, index `(business_id, status)`.
- **`store_members`**: `id`, `store_id`, `user_id`, `role` (`STORE_MANAGER`/`CASHIER`), `status`, `assigned_at`. Unique `(store_id, user_id)`.
- **`store_settings`**: 1-to-1 with `stores` (unique `store_id`). Check constraints enforce positive `maximum_queue_size`, `default_estimated_wait_minutes`, `auto_expire_minutes`, and `auto_recall_minutes`.

### 3. QR Code Management

- **`store_qr_codes`**: `id`, `store_id`, `token_hash` (SHA-256, unique), `encrypted_token` (Fernet-encrypted ciphertext cleared on revocation), `status` (`ACTIVE`/`PAUSED`/`REVOKED`), `scans_today`, `total_scans`, `scans_date`, `generated_at`, `revoked_at`, `created_at`.
- **Partial Unique Index:** `uq_store_qr_codes_one_live_per_store ON store_qr_codes (store_id) WHERE status IN ('ACTIVE', 'PAUSED')`.
  - Guarantees at most one live QR code per store while preserving historical revoked records.
  - Public lookups use indexed `token_hash`; authorized staff retrieve printable URLs via server-side authenticated decryption without ever exposing `token_hash`.

### 4. Tables & Concurrency-Safe Assignments

- **`restaurant_tables`**: `id`, `store_id`, `table_number`, `capacity` (`CHECK capacity > 0`), `zone`, `status`, `description`, `created_at`, `updated_at`. Unique `(store_id, table_number)`, index `(store_id, status)`.
- **`table_assignments`**: `id`, `table_id`, `queue_ticket_id`, `assigned_by` (`SET NULL`), `assigned_at`, `released_at`, `status` (`ACTIVE`/`RELEASED`).
- **Partial Unique Indexes:**
  - `uq_table_assignments_active_table ON table_assignments (table_id) WHERE status = 'ACTIVE'`
  - `uq_table_assignments_active_ticket ON table_assignments (queue_ticket_id) WHERE status = 'ACTIVE'`
  - Combined with transactional `SELECT ... FOR UPDATE` row locking in `table_service` and `queue_service`, these make duplicate active table assignments impossible even under concurrent cashier clicks.

### 5. Queue Counters, Tickets & Activity History

- **`queue_counters`**: `id`, `store_id`, `queue_date`, `prefix`, `last_number` (`CHECK >= 0`), `updated_at`. Unique `(store_id, queue_date, prefix)`.
  - Incremented atomically via PostgreSQL `INSERT ... ON CONFLICT (store_id, queue_date, prefix) DO UPDATE SET last_number = queue_counters.last_number + 1 RETURNING last_number`.
  - Respects each store's IANA `timezone` and `queue_reset_policy` (`DAILY` or `NEVER`).
- **`queue_tickets`**: `id`, `store_id`, `queue_date`, `queue_number`, `customer_name`, `customer_phone`, `country_code`, `party_size` (`CHECK > 0`), `notes`, `tracking_token_hash` (SHA-256, unique), `status`, `customer_acknowledged`, `joined_at`, `notified_at`, `seated_at`, `cancelled_at`, `expired_at`, `estimated_wait_minutes`, `notification_attempts`, `created_at`, `updated_at`.
  - Defense-in-depth unique constraint `(store_id, queue_date, queue_number)`.
  - Composite indexes `(store_id, status, joined_at)`, `(store_id, queue_date)`, `(status, notified_at)`.
- **`queue_events`**: Immutable event trail per ticket. Index `(queue_ticket_id, created_at)`.

### 6. Web Push & Notification History

- **`push_subscriptions`**: `id`, `endpoint` (unique), `p256dh`, `auth`, `expiration_time`, `user_agent`, `is_active`, `created_at`, `updated_at`.
- **`ticket_push_subscriptions`**: Many-to-many link between `queue_tickets` and `push_subscriptions` with `sound_enabled` preference. Unique `(queue_ticket_id, push_subscription_id)`.
- **`notifications`**: Full delivery ledger (`PENDING`, `SENT`, `DELIVERED`, `FAILED`, `error_message`, `sent_at`). Indexes `(store_id, created_at)` and `(queue_ticket_id)`.

### 7. Subscriptions, Audit Logs & Platform Settings

- **`subscription_plans`**: Financial prices stored as `NUMERIC(10, 2)`, positive check constraints on `maximum_stores`, `maximum_employees`, `maximum_monthly_tickets`.
- **`business_subscriptions`**: Tracks active/trialing plan per business. Index `(business_id, status)`.
- **`audit_logs`**: Tenant-scoped audit ledger with indexes on `(business_id, created_at)`, `(store_id, created_at)`, `(user_id, created_at)`, `action`, and `created_at`.
- **`platform_settings`**: Singleton configuration row for global onboarding, maintenance banner, and audit retention settings.
