# QueueMate API Documentation

**Base REST URL:** `/api/v1`  
**WebSocket Base:** `/ws/v1`  
**Interactive Docs (Dev):** `/docs` and `/openapi.json`

---

## 1. Standard Response Envelope

### Success Response

```json
{
  "success": true,
  "message": "Operation completed successfully",
  "data": {},
  "meta": null
}
```

Paginated endpoints populate `meta`:

```json
{
  "page": 1,
  "page_size": 20,
  "total": 42,
  "total_pages": 3
}
```

### Error Response

```json
{
  "success": false,
  "message": "Cannot transition queue ticket from SEATED to NOTIFIED.",
  "error": {
    "code": "INVALID_QUEUE_TRANSITION",
    "details": {
      "current_status": "SEATED",
      "target_status": "NOTIFIED"
    }
  }
}
```

---

## 2. Authentication & Security Headers

- Authenticated endpoints require `Authorization: Bearer <access_token>`.
- Access tokens expire after `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (default 15 minutes).
- Refresh tokens are opaque, stored SHA-256 hashed, and rotate on every `POST /api/v1/auth/refresh`.
- **Replay Detection:** Presenting an already-rotated refresh token immediately revokes the entire token family and returns `401 REFRESH_TOKEN_REUSED`.
- Every HTTP response includes `X-Request-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, and `Permissions-Policy`.

---

## 3. Role-Based Access Control (RBAC)

| Role | Scope | Key Capabilities |
|---|---|---|
| `SUPER_ADMIN` | Global platform | Manage all businesses, stores, subscription plans, platform settings, global analytics, and platform audit logs |
| `BUSINESS_OWNER` | Owned business(es) | Manage business profile, stores, employees, store settings, subscription tier, business/store analytics, business audit logs |
| `STORE_MANAGER` | Assigned store(s) | Manage queue, tables, QR codes, store settings, store notifications, store analytics, store audit logs |
| `CASHIER` | Assigned store(s) | View/operate queue (add walk-in, notify, recall, requeue, seat, skip, cancel), view/assign/release tables, view QR, view store notifications & analytics |
| `CUSTOMER` | Single ticket | Unauthenticated access strictly via opaque `tracking_token` (status, timeline, cancel if enabled, acknowledge, Web Push registration) |

> **Tenant Isolation Rule:** Client-supplied `business_id`, `store_id`, `user_id`, or `role` are never trusted. All tenant ownership and membership checks are enforced server-side from the authenticated user's database records.

---

## 4. REST Endpoints Reference

### Health

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/` | Public | Service identity and version |
| `GET` | `/health` | Public | Overall status + database check |
| `GET` | `/health/live` | Public | Fast process liveness probe |
| `GET` | `/health/ready` | Public | Readiness probe verifying PostgreSQL connectivity |

### Authentication (`/api/v1/auth`)

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/api/v1/auth/register` | Public | Register user (and optionally onboard business + flagship store + QR) |
| `POST` | `/api/v1/auth/login` | Public | Authenticate with email/password (rate-limited) and issue JWT + refresh token |
| `POST` | `/api/v1/auth/refresh` | Public | Rotate refresh token and obtain fresh access token |
| `POST` | `/api/v1/auth/logout` | Bearer | Revoke refresh token (or all sessions via `revoke_all: true`) |
| `GET` | `/api/v1/auth/me` | Bearer | Current user profile, primary role, business & store memberships |
| `GET` | `/api/v1/auth/sessions` | Bearer | List active refresh-token sessions |
| `POST` | `/api/v1/auth/change-password` | Bearer | Verify current password, update Argon2id hash, revoke all sessions |
| `POST` | `/api/v1/auth/forgot-password` | Public | Initiate single-use password reset token (non-enumerating) |
| `POST` | `/api/v1/auth/reset-password` | Public | Complete password reset using single-use token |
| `POST` | `/api/v1/auth/verify-email` | Public | Verify email address using single-use token |
| `POST` | `/api/v1/auth/deactivate` | Bearer | Soft-deactivate account after password confirmation |

### Users (`/api/v1/users`)

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/api/v1/users/me` | Bearer | Retrieve authenticated user profile |
| `PATCH` | `/api/v1/users/me` | Bearer | Update `full_name`, `phone_number`, `profile_image` |

### Businesses & Platform Settings

| Method | Path | Auth / Role | Description |
|---|---|---|---|
| `GET` | `/api/v1/businesses` | Bearer | Paginated list scoped to authorized businesses (`SUPER_ADMIN` sees all) |
| `POST` | `/api/v1/businesses` | Bearer | Create business tenant with initial subscription |
| `GET` | `/api/v1/businesses/{business_id}` | Member / Admin | Business profile with store count and tier |
| `PATCH` | `/api/v1/businesses/{business_id}` | Owner / Admin | Update branding, contact info, notification preferences |
| `PATCH` | `/api/v1/businesses/{business_id}/status` | `SUPER_ADMIN` | Activate / suspend business |
| `GET` | `/api/v1/platform/settings` | `SUPER_ADMIN` | Global platform settings |
| `PATCH` | `/api/v1/platform/settings` | `SUPER_ADMIN` | Update platform settings |

### Stores & Store Settings (`/api/v1/stores`)

| Method | Path | Auth / Role | Description |
|---|---|---|---|
| `GET` | `/api/v1/stores` | Bearer | List authorized stores (filters: `business_id`, `status`, `search`) |
| `POST` | `/api/v1/stores` | Owner / Admin | Create store (enforces plan `maximum_stores` limit), default settings & active QR |
| `GET` | `/api/v1/stores/{store_id}` | Store Member+ | Store details |
| `PATCH` | `/api/v1/stores/{store_id}` | Manager+ | Update store metadata & 7-day `opening_hours` |
| `PATCH` | `/api/v1/stores/{store_id}/status` | Manager+ | Change store status (`OPEN`, `BUSY`, `PAUSED`, `CLOSED`, `INACTIVE`) |
| `GET` | `/api/v1/stores/{store_id}/settings` | Store Member+ | Get queue settings, wait-time config, customer messaging |
| `PATCH` | `/api/v1/stores/{store_id}/settings` | Manager+ | Update queue prefix, capacity, reset policy, expiration, display flags |

### Employees (`/api/v1/employees`)

| Method | Path | Auth / Role | Description |
|---|---|---|---|
| `GET` | `/api/v1/employees` | Manager+ | List employees scoped to caller's business(es) |
| `POST` | `/api/v1/employees` | Owner / Admin | Create employee (enforces plan `maximum_employees` limit) and assign stores |
| `GET` | `/api/v1/employees/{employee_id}` | Manager+ | Employee profile and store assignments |
| `PATCH` | `/api/v1/employees/{employee_id}` | Owner / Admin | Update employee details, role, status, or assigned stores |
| `DELETE` | `/api/v1/employees/{employee_id}` | Owner / Admin | Remove employee from business & revoke store memberships |
| `POST` | `/api/v1/employees/{employee_id}/assign-store` | Owner / Admin | Assign employee to a store within the same business |

### Queue Management (`/api/v1/queues` & `/api/v1/stores/{store_id}/queue`)

| Method | Path | Auth / Role | Description |
|---|---|---|---|
| `POST` | `/api/v1/queues/join` | Public (`qr_token`) or Cashier+ (`store_id`) | Join queue atomically; returns ticket and raw `tracking_token` **once** |
| `GET` | `/api/v1/stores/{store_id}/queue` | Cashier+ | Store queue summary + filtered/paginated tickets |
| `GET` | `/api/v1/queues/{ticket_id}` | Cashier+ | Ticket details |
| `POST` | `/api/v1/queues/{ticket_id}/notify` | Cashier+ | Transition `WAITING`/`SKIPPED` → `NOTIFIED`, optional table reserve, WS + Web Push |
| `POST` | `/api/v1/queues/{ticket_id}/recall` | Cashier+ | Recall `NOTIFIED`/`SKIPPED` customer, increment attempt counter, WS + Web Push |
| `POST` | `/api/v1/queues/{ticket_id}/requeue` | Cashier+ | Return `NOTIFIED` ticket → `WAITING`, release reserved table |
| `POST` | `/api/v1/queues/{ticket_id}/seat` | Cashier+ | Seat `NOTIFIED` ticket with optional `table_id` (row-locked capacity & availability checks) |
| `POST` | `/api/v1/queues/{ticket_id}/skip` | Cashier+ | Transition `NOTIFIED` → `SKIPPED`, release reserved table |
| `POST` | `/api/v1/queues/{ticket_id}/cancel` | Cashier+ | Cancel non-terminal ticket, release reserved table |
| `GET` | `/api/v1/queues/{ticket_id}/events` | Cashier+ | Full activity history for ticket |

#### Queue Join Example

Request (`POST /api/v1/queues/join`):

```json
{
  "qr_token": "your-unpredictable-qr-token",
  "customer_name": "Alex Rivera",
  "country_code": "+1",
  "customer_phone": "415-555-0199",
  "party_size": 4
}
```

Response (`201 Created`):

```json
{
  "success": true,
  "message": "Successfully joined the queue",
  "data": {
    "ticket": {
      "id": "a7f2...",
      "store_id": "11b4...",
      "queue_date": "2026-11-30",
      "queue_number": "A-001",
      "customer_name": "Alex Rivera",
      "party_size": 4,
      "status": "WAITING",
      "estimated_wait_minutes": 8
    },
    "tracking_token": "opaque-high-entropy-token-returned-once",
    "tracking_url": "http://localhost:3000/queue/opaque-high-entropy-token-returned-once",
    "groups_ahead": 1,
    "people_ahead": 2,
    "estimated_wait_minutes": 8
  },
  "meta": null
}
```

### Table Management

| Method | Path | Auth / Role | Description |
|---|---|---|---|
| `GET` | `/api/v1/stores/{store_id}/tables` | Cashier+ | List tables (`status`, `available_only`, `min_capacity`) with active assignment summary |
| `POST` | `/api/v1/stores/{store_id}/tables` | Manager+ | Create table (unique `table_number` per store) |
| `GET` | `/api/v1/tables/{table_id}` | Cashier+ | Table details |
| `PATCH` | `/api/v1/tables/{table_id}` | Manager+ | Update capacity, zone, number, status, description |
| `DELETE` | `/api/v1/tables/{table_id}` | Manager+ | Delete table (blocked while actively assigned) |
| `POST` | `/api/v1/tables/{table_id}/assign` | Cashier+ | Concurrency-safe `SEAT` or `RESERVE` assignment |
| `POST` | `/api/v1/tables/{table_id}/release` | Cashier+ | Release active assignment and mark table `AVAILABLE` |

### QR Codes

| Method | Path | Auth / Role | Description |
|---|---|---|---|
| `POST` | `/api/v1/stores/{store_id}/qr-code` | Manager+ | Create or return live store QR code |
| `GET` | `/api/v1/stores/{store_id}/qr-code` | Cashier+ | Get QR metadata and `public_url` (never exposes `token_hash`) |
| `POST` | `/api/v1/stores/{store_id}/qr-code/regenerate` | Manager+ | Revoke old token and issue new unpredictable token |
| `POST` | `/api/v1/stores/{store_id}/qr-code/revoke` | Manager+ | Revoke active QR code |
| `PATCH` | `/api/v1/stores/{store_id}/qr-code/status` | Manager+ | Toggle `ACTIVE` / `PAUSED` |
| `GET` | `/api/v1/public/qr/{token}` | Public (Rate-limited) | Resolve public QR token to safe store info & current wait |

### Customer Public Tracking (`/api/v1/public/queue`)

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/api/v1/public/queue/{tracking_token}` | Public (Rate-limited) | Ticket status, groups ahead, estimated wait, assigned table, VAPID public key |
| `GET` | `/api/v1/public/queue/{tracking_token}/events` | Public (Rate-limited) | Sanitized ticket timeline |
| `POST` | `/api/v1/public/queue/{tracking_token}/cancel` | Public (Rate-limited) | Cancel own ticket (enforces `allow_customer_cancellation`) |
| `POST` | `/api/v1/public/queue/{tracking_token}/acknowledge` | Public (Rate-limited) | Acknowledge table-ready notification |
| `POST` | `/api/v1/public/queue/{tracking_token}/push-subscription` | Public (Rate-limited) | Register Web Push subscription for ticket |
| `DELETE` | `/api/v1/public/queue/{tracking_token}/push-subscription` | Public (Rate-limited) | Unregister Web Push subscription |

### Notifications, Analytics, Subscriptions & Audit Logs

| Method | Path | Auth / Role | Description |
|---|---|---|---|
| `GET` | `/api/v1/stores/{store_id}/notifications` | Cashier+ | Store notification delivery history |
| `GET` | `/api/v1/notifications/{notification_id}` | Cashier+ | Single notification details |
| `GET` | `/api/v1/analytics/platform` | `SUPER_ADMIN` | Platform-wide SQL aggregations |
| `GET` | `/api/v1/analytics/business` | Owner / Admin | Business KPIs, store comparisons, daily trend |
| `GET` | `/api/v1/analytics/stores/{store_id}` | Cashier+ | Store volume, served, avg wait, daily & monthly trends |
| `GET` | `/api/v1/analytics/stores/{store_id}/queue` | Cashier+ | Real-time active queue & table counts |
| `GET` | `/api/v1/analytics/stores/{store_id}/peak-hours` | Cashier+ | Hourly guest volume & wait aggregation |
| `GET` | `/api/v1/subscription-plans` | Public | Active subscription plans |
| `POST` | `/api/v1/subscription-plans` | `SUPER_ADMIN` | Create plan |
| `PATCH` | `/api/v1/subscription-plans/{plan_id}` | `SUPER_ADMIN` | Update plan |
| `GET` | `/api/v1/businesses/{business_id}/subscription` | Owner / Admin | Active business subscription + live quota usage |
| `PATCH` | `/api/v1/businesses/{business_id}/subscription` | Owner / Admin | Switch plan / billing interval |
| `GET` | `/api/v1/audit-logs` | Manager+ | Tenant-scoped paginated audit trail |
| `GET` | `/api/v1/audit-logs/{audit_log_id}` | Manager+ | Single audit log entry |

---

## 5. WebSocket Protocol

### Store Dashboard Socket

- **URL:** `ws://<host>/ws/v1/stores/{store_id}?token=<jwt_access_token>` (or `Authorization: Bearer <token>` header)
- **Auth Failure Codes:** `4401` (invalid/missing JWT), `4403` (unauthorized store)
- **Keepalive:** Client sends `"ping"`, server replies `{"event": "pong", "data": {}}`
- **Events:**
  - `connection.established`
  - `queue.customer_joined`
  - `queue.customer_notified`
  - `queue.customer_recalled`
  - `queue.customer_seated`
  - `queue.customer_skipped`
  - `queue.customer_cancelled`
  - `queue.customer_expired`
  - `queue.customer_acknowledged`
  - `table.created`, `table.updated`, `table.assigned`, `table.released`

### Customer Tracking Socket

- **URL:** `ws://<host>/ws/v1/customers/{tracking_token}`
- **Auth Failure Code:** `4404` (invalid tracking token)
- **Initial Payload:** `{"event": "queue.snapshot", "data": <PublicTicketStatusResponse>}`
- **Events:**
  - `queue.status_changed`
  - `queue.position_changed`
  - `queue.table_ready`
  - `queue.cancelled`
