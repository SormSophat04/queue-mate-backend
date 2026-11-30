from __future__ import annotations

import pytest

from tests.conftest import (
    auth_headers,
    create_superuser_and_login,
    register_owner_with_business,
)


@pytest.mark.asyncio
async def test_multi_tenant_isolation_rbac_and_subscription_limits(client, db_session):
    _, admin_token = await create_superuser_and_login(db_session, client)

    # Create PRO plan via Super Admin so upgrade works later
    pro_plan = await client.post(
        "/api/v1/subscription-plans",
        headers=auth_headers(admin_token),
        json={
            "tier": "PRO",
            "name": "Pro",
            "description": "Multi-store plan",
            "price": "79.00",
            "yearly_price": "790.00",
            "maximum_stores": 5,
            "maximum_employees": 25,
            "maximum_monthly_tickets": 10000,
            "features": ["5 stores", "25 employees"],
        },
    )
    assert pro_plan.status_code == 201, pro_plan.text

    # Onboard Business A (starts on Free plan: max 1 store, max 3 active members)
    owner_a = await register_owner_with_business(
        client, email="owner.a@tenant-a.com", business_name="Tenant A Coffee"
    )
    token_a = owner_a["tokens"]["access_token"]
    biz_a = owner_a["onboarding"]["business_id"]
    store_a1 = owner_a["onboarding"]["store_id"]

    # Onboard Business B
    owner_b = await register_owner_with_business(
        client, email="owner.b@tenant-b.com", business_name="Tenant B Ramen"
    )
    token_b = owner_b["tokens"]["access_token"]
    biz_b = owner_b["onboarding"]["business_id"]
    store_b1 = owner_b["onboarding"]["store_id"]

    # --- Subscription Limit Enforcement ---
    # Business A already has 1 flagship store on FREE plan (max 1) -> creating a 2nd store must fail!
    limit_resp = await client.post(
        "/api/v1/stores",
        headers=auth_headers(token_a),
        json={
            "business_id": biz_a,
            "name": "Tenant A Branch 2",
            "store_code": "TA02",
        },
    )
    assert limit_resp.status_code == 403
    assert limit_resp.json()["error"]["code"] == "PLAN_LIMIT_EXCEEDED"

    # Upgrade Business A to PRO plan -> creating 2nd store now succeeds!
    upgrade = await client.patch(
        f"/api/v1/businesses/{biz_a}/subscription",
        headers=auth_headers(token_a),
        json={"tier": "PRO"},
    )
    assert upgrade.status_code == 200

    store_a2_resp = await client.post(
        "/api/v1/stores",
        headers=auth_headers(token_a),
        json={
            "business_id": biz_a,
            "name": "Tenant A Branch 2",
            "store_code": "TA02",
            "initial_tables_count": 2,
        },
    )
    assert store_a2_resp.status_code == 201, store_a2_resp.text
    store_a2 = store_a2_resp.json()["data"]["id"]

    # --- Cross-Business Tenant Isolation ---
    assert (
        await client.get(f"/api/v1/businesses/{biz_b}", headers=auth_headers(token_a))
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/v1/businesses/{biz_b}", headers=auth_headers(token_a), json={"name": "Hacked"}
        )
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/stores/{store_b1}", headers=auth_headers(token_a))
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/stores/{store_b1}/queue", headers=auth_headers(token_a))
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/businesses/{biz_b}/subscription", headers=auth_headers(token_a))
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/analytics/stores/{store_b1}", headers=auth_headers(token_a))
    ).status_code == 403

    # Business Owner cannot access platform-only endpoints
    assert (
        await client.get("/api/v1/analytics/platform", headers=auth_headers(token_a))
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/v1/businesses/{biz_a}/status",
            headers=auth_headers(token_a),
            json={"status": "SUSPENDED"},
        )
    ).status_code == 403

    # --- Role-Based & Cross-Store Isolation within Same Business ---
    # Owner A hires Cashier assigned ONLY to store_a1
    cashier_resp = await client.post(
        "/api/v1/employees",
        headers=auth_headers(token_a),
        json={
            "business_id": biz_a,
            "full_name": "Sofia Cashier",
            "email": "sofia@tenant-a.com",
            "password": "CashierPass123!",
            "role": "CASHIER",
            "store_ids": [store_a1],
        },
    )
    assert cashier_resp.status_code == 201, cashier_resp.text
    cashier_emp_id = cashier_resp.json()["data"]["id"]

    cashier_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "sofia@tenant-a.com", "password": "CashierPass123!"},
    )
    assert cashier_login.status_code == 200
    cashier_token = cashier_login.json()["data"]["tokens"]["access_token"]

    # Cashier CAN read assigned store_a1 queue & QR
    assert (
        await client.get(f"/api/v1/stores/{store_a1}/queue", headers=auth_headers(cashier_token))
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/stores/{store_a1}/qr-code", headers=auth_headers(cashier_token))
    ).status_code == 200

    # Cashier CANNOT regenerate QR, update store settings, create tables, or view audit logs
    assert (
        await client.post(
            f"/api/v1/stores/{store_a1}/qr-code/regenerate", headers=auth_headers(cashier_token)
        )
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/v1/stores/{store_a1}/settings",
            headers=auth_headers(cashier_token),
            json={"maximum_queue_size": 10},
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/v1/stores/{store_a1}/tables",
            headers=auth_headers(cashier_token),
            json={"table_number": "T99", "capacity": 4},
        )
    ).status_code == 403
    assert (
        await client.get("/api/v1/audit-logs", headers=auth_headers(cashier_token))
    ).status_code == 403

    # Cashier CANNOT access unassigned store_a2 even inside the SAME business!
    assert (
        await client.get(f"/api/v1/stores/{store_a2}/queue", headers=auth_headers(cashier_token))
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/stores/{store_a2}/tables", headers=auth_headers(cashier_token))
    ).status_code == 403

    # Owner assigns Cashier to store_a2 -> now Cashier CAN access store_a2!
    assign_res = await client.post(
        f"/api/v1/employees/{cashier_emp_id}/assign-store",
        headers=auth_headers(token_a),
        json={"store_id": store_a2, "role": "CASHIER"},
    )
    assert assign_res.status_code == 200
    assert (
        await client.get(f"/api/v1/stores/{store_a2}/queue", headers=auth_headers(cashier_token))
    ).status_code == 200

    # Owner A CANNOT assign their employee to Business B's store!
    cross_assign = await client.post(
        f"/api/v1/employees/{cashier_emp_id}/assign-store",
        headers=auth_headers(token_a),
        json={"store_id": store_b1, "role": "CASHIER"},
    )
    assert cross_assign.status_code == 403

    # Super Admin has global read/write oversight across both businesses
    admin_biz_list = await client.get("/api/v1/businesses", headers=auth_headers(admin_token))
    assert admin_biz_list.status_code == 200
    assert len(admin_biz_list.json()["data"]) == 2
    assert (
        await client.get(f"/api/v1/stores/{store_b1}/queue", headers=auth_headers(admin_token))
    ).status_code == 200
    assert (
        await client.get("/api/v1/analytics/platform", headers=auth_headers(admin_token))
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/businesses/{biz_a}", headers=auth_headers(token_b))
    ).status_code == 403
