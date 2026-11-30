from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.endpoints import (
    analytics,
    audit_logs,
    auth,
    businesses,
    customer,
    employees,
    notifications,
    qr_codes,
    queue,
    stores,
    subscriptions,
    tables,
    users,
)

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(businesses.router)
api_router.include_router(stores.router)
api_router.include_router(employees.router)
api_router.include_router(queue.router)
api_router.include_router(tables.router)
api_router.include_router(qr_codes.router)
api_router.include_router(customer.router)
api_router.include_router(notifications.router)
api_router.include_router(analytics.router)
api_router.include_router(subscriptions.router)
api_router.include_router(audit_logs.router)
