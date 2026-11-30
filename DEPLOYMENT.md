# Deployment Guide — Neon PostgreSQL + FastAPI Cloud

## Important Platform Clarification

The managed FastAPI hosting service is **FastAPI Cloud** (`https://fastapicloud.com`), built by the FastAPI team (`tiangolo`), deployed using the official FastAPI CLI (`uv run fastapi deploy`). It is a separate service from Cloudflare.

This backend is preconfigured for FastAPI Cloud via `backend/pyproject.toml`:

```toml
[tool.fastapi]
entrypoint = "app.main:app"
```

Docker is **not** required for FastAPI Cloud (it builds directly from `pyproject.toml` and `uv.lock`).

---

## Part 1 — Neon PostgreSQL Setup

1. Sign in to [Neon Console](https://console.neon.tech) and create a new project (e.g., `queuemate-prod`) in the region closest to your API deployment.
2. Create or select your production database (`neondb` or `queuemate`) and database role with least-privilege credentials.
3. Copy **both** connection strings from the Neon dashboard:
   - **Pooled connection string** (hostname contains `-pooler.`, backed by PgBouncer) → use for `DATABASE_URL` (runtime API traffic).
   - **Direct connection string** (no `-pooler.`) → use for `DATABASE_URL_DIRECT` (Alembic migrations).
4. **How QueueMate handles Neon + `asyncpg` automatically** (`app/db/session.py`):
   - Converts `postgresql://` / `postgres://` to `postgresql+asyncpg://`.
   - Strips libpq-only query parameters (`sslmode`, `channel_binding`, etc.) so `asyncpg` never rejects Neon's default connection string.
   - Maps `sslmode=require` (and any `*.neon.tech` host) to a proper TLS `ssl.SSLContext`.
   - Automatically sets `statement_cache_size=0` whenever the hostname contains `-pooler.` (required for PgBouncer transaction pooling).
   - Enables `pool_pre_ping=true` and `pool_recycle=300` to recover cleanly after Neon compute auto-suspension.
5. **Recommended Neon Pool Sizing (per worker):**
   - `DATABASE_POOL_SIZE=5`
   - `DATABASE_MAX_OVERFLOW=10`
   - `DATABASE_POOL_RECYCLE=300`
   - `DATABASE_POOL_PRE_PING=true`

---

## Part 2 — Apply Migrations & Seed Initial Data

Run migrations against Neon **before** sending production traffic (using `DATABASE_URL_DIRECT`):

```bash
cd backend

# Set Neon connection strings in your local shell or temporary migration env
# Verify revision status
uv run alembic current

# Apply schema migrations to Neon
uv run alembic upgrade head

# Seed default subscription plans & initial Super Admin
# (Requires INITIAL_SUPER_ADMIN_EMAIL and INITIAL_SUPER_ADMIN_PASSWORD in env)
uv run python scripts/seed.py
```

> Never run `scripts/seed.py --with-demo` in production (the script actively refuses demo seeding when `APP_ENV=production`).

---

## Part 3 — FastAPI Cloud Deployment

### 1. Authenticate & Link the Backend Directory

Ensure you run commands from the `backend/` directory (the application root):

```bash
cd backend
uv run fastapi login
```

### 2. Configure Production Environment Variables & Secrets

In the **FastAPI Cloud Dashboard** → **App Details** → **Environment Variables** (mark secrets with the **Secret** toggle):

| Variable | Secret? | Example / Notes |
|---|---|---|
| `APP_ENV` | No | `production` |
| `DEBUG` | No | `false` |
| `DATABASE_URL` | **Yes** | Neon **pooled** connection string (`?sslmode=require`) |
| `DATABASE_URL_DIRECT` | **Yes** | Neon **direct** connection string (used for migrations) |
| `DATABASE_POOL_SIZE` | No | `5` |
| `DATABASE_MAX_OVERFLOW` | No | `10` |
| `DATABASE_POOL_RECYCLE` | No | `300` |
| `DATABASE_POOL_PRE_PING` | No | `true` |
| `JWT_SECRET_KEY` | **Yes** | Random 48+ byte secret (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `TOKEN_ENCRYPTION_KEY` | **Yes** | Optional Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | No | `15` |
| `JWT_REFRESH_TOKEN_EXPIRE_DAYS` | No | `30` |
| `CORS_ORIGINS` | No | Exact frontend origins, e.g. `https://app.queuemate.com` (never `*`) |
| `FRONTEND_URL` | No | `https://app.queuemate.com` |
| `REDIS_URL` | **Yes** | Managed Redis URL (Upstash/Redis Cloud) for multi-instance WebSockets & rate limiting |
| `VAPID_PUBLIC_KEY` | No | Generated via `uv run python scripts/generate_vapid.py` |
| `VAPID_PRIVATE_KEY` | **Yes** | Generated via `uv run python scripts/generate_vapid.py` |
| `VAPID_SUBJECT` | No | `mailto:support@yourdomain.com` |
| `ENABLE_DOCS_IN_PRODUCTION` | No | `false` (set `true` only if exposing `/docs` behind auth/VPN) |
| `LOG_LEVEL` | No | `INFO` |

> Startup validation in `app/core/config.py` blocks production boot if `DEBUG=true`, `JWT_SECRET_KEY` is weak/default, or `CORS_ORIGINS` contains `*`.

### 3. Deploy

```bash
cd backend
uv run fastapi deploy
```

FastAPI Cloud reads `pyproject.toml`, `uv.lock`, and `[tool.fastapi] entrypoint = "app.main:app"`, builds the Python 3.12+/3.13 environment, provisions HTTPS, and prints your live URL (e.g. `https://<your-app>.fastapicloud.dev`).

### 4. Optional GitHub Automatic Deployments

You can connect your GitHub repository directly in the FastAPI Cloud dashboard (setting **Root Directory** to `backend`) or scaffold a GitHub Actions workflow via:

```bash
uv run fastapi cloud setup-ci
```

---

## Part 4 — Production Verification Checklist

Replace `API_URL` with the actual deployed URL from FastAPI Cloud:

```bash
# 1. Root & health checks
curl -fsS "$API_URL/"
curl -fsS "$API_URL/health/live"
curl -fsS "$API_URL/health/ready"

# 2. CORS preflight check from frontend origin
curl -i -X OPTIONS "$API_URL/api/v1/auth/login" \
  -H "Origin: https://app.queuemate.com" \
  -H "Access-Control-Request-Method: POST"

# 3. Authentication & token rotation
# POST $API_URL/api/v1/auth/login -> verify access_token + refresh_token
# GET  $API_URL/api/v1/auth/me    -> verify 200 OK
# POST $API_URL/api/v1/auth/refresh -> verify rotated token pair

# 4. Public QR & Queue workflow
# GET  $API_URL/api/v1/public/qr/<token>
# POST $API_URL/api/v1/queues/join
# GET  $API_URL/api/v1/public/queue/<tracking_token>

# 5. WebSocket handshake (e.g. via wscat)
# wscat -c "wss://<host>/ws/v1/customers/<tracking_token>"
```

---

## Part 5 — Troubleshooting

- **`TypeError: connect() got an unexpected keyword argument 'channel_binding'`**: Verify you are using `app/db/session.py` (`prepare_asyncpg_url_and_connect_args`) and not passing raw `DATABASE_URL` directly to `asyncpg.connect()`.
- **`DuplicatePreparedStatementError` on Neon pooled endpoint**: Ensure your Neon pooled URL contains `-pooler.` so `statement_cache_size=0` is engaged automatically.
- **Connection drops after idle periods**: Neon auto-suspends idle compute; keep `DATABASE_POOL_PRE_PING=true` and `DATABASE_POOL_RECYCLE=300`.
- **WebSocket broadcasts not reaching clients on another worker**: Configure `REDIS_URL` with a reachable Redis instance; check logs for `"WebSocket manager connected to Redis Pub/Sub"`.
- **Web Push marked `FAILED`**: Verify `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `VAPID_SUBJECT` (`mailto:` or `https:`) are set and match the key used by the frontend service worker.
