# Frontend Integration Guide (Next.js QueueMate Frontend)

This guide connects the existing Next.js frontend (`frontend/`) to the FastAPI backend (`backend/`) while preserving all existing frontend routes and UI components.

---

## 1. Environment Variables (`frontend/.env.local`)

```env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api/v1
NEXT_PUBLIC_WS_BASE_URL=ws://localhost:8000/ws/v1
```

In production, use `https://` and `wss://` pointing to your deployed FastAPI Cloud URL, and add your exact frontend origin to `CORS_ORIGINS` in the backend environment.

---

## 2. API Envelope & HTTP Client Pattern

All backend REST endpoints return the standard envelope:

```ts
export interface ApiSuccess<T, M = null> {
  success: true;
  message: string;
  data: T;
  meta: M;
}

export interface ApiError {
  success: false;
  message: string;
  error: {
    code: string;
    details: Record<string, unknown>;
  };
}
```

### Recommended Token Handling

- Store the short-lived `access_token` in memory (React context / state) rather than `localStorage` when possible.
- Store the `refresh_token` in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie via a lightweight Next.js Route Handler proxy (recommended for production) or handle automatic 401 refresh via `POST /api/v1/auth/refresh`.
- Always send `Authorization: Bearer <access_token>` on authenticated staff/owner/admin requests.
- Never send `Authorization` on public customer endpoints (`/public/qr/{token}`, `/public/queue/{tracking_token}`) unless staff is adding a walk-in customer via `POST /api/v1/queues/join`.

---

## 3. Field Mapping (`snake_case` API ↔ `camelCase` Frontend `src/types/models.ts`)

Because FastAPI uses idiomatic `snake_case` JSON and `frontend/src/types/models.ts` uses `camelCase`, map responses inside `frontend/src/lib/api-client.ts` or your service adapters:

| Entity | Frontend (`src/types/models.ts`) | Backend API (`/api/v1`) | Notes |
|---|---|---|---|
| **User** | `fullName`, `phone`, `role`, `isActive` | `full_name`, `phone_number`, `primary_role`, `is_active` | `memberships` & `store_assignments` provide exact multi-business/store scope |
| **Business** | `logoText`, `brandColor`, `phone`, `subscriptionTier`, `notificationPrefs` | `logo_text`, `brand_color`, `phone_number`, `subscription_tier`, `notification_prefs` | `store_count` included directly |
| **Store** | `businessId`, `code`, `phone`, `operatingHours` | `business_id`, `store_code`, `phone_number`, `opening_hours` | `opening_hours[]` uses `{ day, open, close, is_closed }` |
| **StoreSettings** | `maxQueueSize`, `baseWaitMinutesPerGroup`, `allowOnlineJoin`, `soundAlertDefault` | `maximum_queue_size`, `default_estimated_wait_minutes`, `allow_guest_queue`, `sound_enabled` | Plus `allow_customer_cancellation`, `require_customer_phone`, `queue_reset_policy` |
| **StoreQRCode** | `publicUrl`, `isActive`, `scansToday`, `totalScans` | `public_url`, `status` (`ACTIVE`/`PAUSED`/`REVOKED`), `scans_today`, `total_scans` | `token_hash` is never returned; extract display token from `public_url` if needed |
| **RestaurantTable** | `tableNumber`, `currentTicketId` | `table_number`, `current_ticket_id`, `active_assignment` | Includes active ticket number & party size |
| **QueueTicket** | `queueNumber`, `customerName`, `phoneNumber`, `countryCode`, `partySize`, `notificationCount`, `assignedTableId` | `queue_number`, `customer_name`, `customer_phone`, `country_code`, `party_size`, `notification_attempts`, `assigned_table_id` | Raw `tracking_token` is returned **once** inside `POST /api/v1/queues/join` response |
| **QueueEvent** | `ticketId`, `type`, `previousStatus`, `newStatus`, `actorName`, `actorRole` | `queue_ticket_id`, `event_type`, `previous_status`, `new_status`, `actor_name`, `actor_role`, `metadata` | Public `/public/queue/{token}/events` omits staff actor details |
| **Notification** | `ticketId`, `type`, `status`, `message` | `queue_ticket_id`, `notification_type`, `delivery_status`, `title`, `body`, `error_message` | Includes `queue_number` & `customer_name` |
| **SubscriptionPlan** | `monthlyPrice`, `yearlyPrice`, `maxStores`, `maxEmployees`, `maxMonthlyTickets` | `price`, `yearly_price`, `maximum_stores`, `maximum_employees`, `maximum_monthly_tickets` | Financial values returned as decimal strings/numbers |

### Resolved Frontend-to-Backend Decisions

1. **QR Code Security:** Frontend mock stored plaintext `qr.token`. Backend stores `token_hash` (for indexed public lookup) + authenticated `encrypted_token` (so staff `GET /stores/{store_id}/qr-code` always gets a valid `public_url`), never returning `token_hash`.
2. **Tracking Token Security:** Backend stores only `tracking_token_hash`. Frontend `/join/[token]` receives `data.tracking_token` once upon `POST /api/v1/queues/join` and routes the customer to `/queue/${data.tracking_token}` (and can save it in `sessionStorage` for convenience).
3. **Walk-in vs QR Join:** Both flows share `POST /api/v1/queues/join`: customers pass `{ qr_token, ... }`, authenticated staff pass `{ store_id, ... }` with Bearer token.

---

## 4. Service-to-Endpoint Mapping

- `authService.loginDemo` → `POST /api/v1/auth/login`
- `authService.registerBusinessDemo` → `POST /api/v1/auth/register` (with `business_name`)
- `businessService.*` → `/api/v1/businesses` & `/api/v1/businesses/{id}/status`
- `storeService.*` → `/api/v1/stores`, `/api/v1/stores/{id}/status`, `/api/v1/stores/{id}/settings`
- `employeeService.*` → `/api/v1/employees` & `/api/v1/employees/{id}/assign-store`
- `qrService.getByToken` → `GET /api/v1/public/qr/{token}`
- `qrService.regenerateToken` → `POST /api/v1/stores/{store_id}/qr-code/regenerate`
- `queueService.joinQueue` → `POST /api/v1/queues/join`
- `queueService.notifyTicket` / `recallTicket` / `requeueTicket` / `markSeated` / `skipTicket` / `cancelTicket` → `/api/v1/queues/{ticket_id}/{action}`
- `queueService.getTicketByTrackingToken` → `GET /api/v1/public/queue/{tracking_token}`
- `queueService.acknowledgeTableReady` → `POST /api/v1/public/queue/{tracking_token}/acknowledge`
- `tableService.*` → `/api/v1/stores/{store_id}/tables` & `/api/v1/tables/{table_id}/{assign|release}`

---

## 5. WebSocket Integration

### Store Operations Desk (`/store/queue` & `/store/tables`)

```ts
const ws = new WebSocket(
  `${process.env.NEXT_PUBLIC_WS_BASE_URL}/stores/${storeId}?token=${encodeURIComponent(accessToken)}`
);

const pingTimer = setInterval(() => {
  if (ws.readyState === WebSocket.OPEN) ws.send("ping");
}, 25_000);

ws.onmessage = (event) => {
  const msg = JSON.parse(event.data);
  if (msg.event.startsWith("queue.") || msg.event.startsWith("table.")) {
    // Invalidate TanStack Query caches or patch local state
  }
};

ws.onclose = () => {
  clearInterval(pingTimer);
  // Schedule exponential backoff reconnect
};
```

### Customer Live Tracker (`/queue/[trackingToken]`)

```ts
const ws = new WebSocket(
  `${process.env.NEXT_PUBLIC_WS_BASE_URL}/customers/${encodeURIComponent(trackingToken)}`
);

ws.onmessage = (event) => {
  const msg = JSON.parse(event.data);
  if (msg.event === "queue.table_ready") {
    // Open CustomerTableReadyOverlay and trigger sound chime if enabled
  }
};
```

---

## 6. Web Push & Service Worker Integration

1. Fetch `vapid_public_key` from `GET /api/v1/public/queue/{tracking_token}`.
2. Register `public/sw.js` in the Next.js PWA:

```js
self.addEventListener("push", (event) => {
  const data = event.data ? event.data.json() : {};
  event.waitUntil(
    self.registration.showNotification(data.title || "Your table is ready!", {
      body: data.body || "Please check in with the host desk.",
      icon: "/icon.svg",
      data: { url: data.url || "/queue" },
      vibrate: [200, 100, 200],
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(clients.openWindow(event.notification.data?.url || "/"));
});
```

3. Subscribe in the customer tracking page and register with the backend:

```ts
const registration = await navigator.serviceWorker.register("/sw.js");
const subscription = await registration.pushManager.subscribe({
  userVisibleOnly: true,
  applicationServerKey: urlBase64ToUint8Array(vapidPublicKey),
});
const json = subscription.toJSON();

await fetch(`${API_BASE}/public/queue/${trackingToken}/push-subscription`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    endpoint: json.endpoint,
    keys: { p256dh: json.keys?.p256dh, auth: json.keys?.auth },
    expiration_time: subscription.expirationTime,
    sound_enabled: true,
  }),
});
```
