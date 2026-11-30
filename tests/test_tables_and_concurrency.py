from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select

from app.models.enums import TableAssignmentStatus
from app.models.table import TableAssignment
from tests.conftest import auth_headers, register_owner_with_business


@pytest.mark.asyncio
async def test_table_crud_capacity_and_duplicate_assignment_protection(client):
    owner = await register_owner_with_business(
        client, email="tables@cafe.com", business_name="Table House"
    )
    token = owner["tokens"]["access_token"]
    store_id = owner["onboarding"]["store_id"]

    # Create table
    t1 = await client.post(
        f"/api/v1/stores/{store_id}/tables",
        headers=auth_headers(token),
        json={"table_number": "T-01", "capacity": 4, "zone": "Main Hall"},
    )
    assert t1.status_code == 201
    t1_id = t1.json()["data"]["id"]

    # Duplicate table number rejected
    dup = await client.post(
        f"/api/v1/stores/{store_id}/tables",
        headers=auth_headers(token),
        json={"table_number": "t-01", "capacity": 2},
    )
    assert dup.status_code == 409

    # Inactive table
    t_inactive = await client.post(
        f"/api/v1/stores/{store_id}/tables",
        headers=auth_headers(token),
        json={"table_number": "T-99", "capacity": 6, "status": "INACTIVE"},
    )
    assert t_inactive.status_code == 201
    t_inactive_id = t_inactive.json()["data"]["id"]

    # Staff adds walk-in party of 6 and party of 2
    large_join = await client.post(
        "/api/v1/queues/join",
        headers=auth_headers(token),
        json={
            "store_id": store_id,
            "customer_name": "Big Group",
            "customer_phone": "415-555-0101",
            "party_size": 6,
        },
    )
    large_ticket_id = large_join.json()["data"]["ticket"]["id"]

    small_join = await client.post(
        "/api/v1/queues/join",
        headers=auth_headers(token),
        json={
            "store_id": store_id,
            "customer_name": "Small Group",
            "customer_phone": "415-555-0102",
            "party_size": 2,
        },
    )
    small_ticket_id = small_join.json()["data"]["ticket"]["id"]

    # Capacity validation rejects party of 6 at 4-seat table
    cap_err = await client.post(
        f"/api/v1/tables/{t1_id}/assign",
        headers=auth_headers(token),
        json={"queue_ticket_id": large_ticket_id, "mode": "SEAT"},
    )
    assert cap_err.status_code == 400
    assert cap_err.json()["error"]["code"] == "INSUFFICIENT_TABLE_CAPACITY"

    # Inactive table rejects assignment
    inactive_err = await client.post(
        f"/api/v1/tables/{t_inactive_id}/assign",
        headers=auth_headers(token),
        json={"queue_ticket_id": large_ticket_id, "mode": "SEAT"},
    )
    assert inactive_err.status_code == 400
    assert inactive_err.json()["error"]["code"] == "TABLE_INACTIVE"

    # Assign small party to T-01 -> succeeds
    assigned = await client.post(
        f"/api/v1/tables/{t1_id}/assign",
        headers=auth_headers(token),
        json={"queue_ticket_id": small_ticket_id, "mode": "SEAT"},
    )
    assert assigned.status_code == 200
    assert assigned.json()["data"]["status"] == "OCCUPIED"
    assert assigned.json()["data"]["current_ticket_id"] == small_ticket_id

    # Cannot delete an occupied table
    del_occupied = await client.delete(f"/api/v1/tables/{t1_id}", headers=auth_headers(token))
    assert del_occupied.status_code == 409

    # Release table -> AVAILABLE, now deletable
    rel = await client.post(f"/api/v1/tables/{t1_id}/release", headers=auth_headers(token))
    assert rel.status_code == 200
    assert rel.json()["data"]["status"] == "AVAILABLE"
    assert rel.json()["data"]["current_ticket_id"] is None

    del_ok = await client.delete(f"/api/v1/tables/{t1_id}", headers=auth_headers(token))
    assert del_ok.status_code == 200


@pytest.mark.asyncio
async def test_concurrent_table_assignment_allows_only_one_winner(client, db_session):
    owner = await register_owner_with_business(
        client, email="race@cafe.com", business_name="Race Bistro"
    )
    token = owner["tokens"]["access_token"]
    store_id = owner["onboarding"]["store_id"]

    tbl = await client.post(
        f"/api/v1/stores/{store_id}/tables",
        headers=auth_headers(token),
        json={"table_number": "Single-Table", "capacity": 4},
    )
    table_id = tbl.json()["data"]["id"]

    ticket_ids: list[str] = []
    for idx in range(5):
        res = await client.post(
            "/api/v1/queues/join",
            headers=auth_headers(token),
            json={
                "store_id": store_id,
                "customer_name": f"Party {idx}",
                "customer_phone": f"415-555-020{idx}",
                "party_size": 2,
            },
        )
        tid = res.json()["data"]["ticket"]["id"]
        await client.post(f"/api/v1/queues/{tid}/notify", headers=auth_headers(token), json={})
        ticket_ids.append(tid)

    # 5 concurrent seat requests competing for the exact same table
    results = await asyncio.gather(
        *[
            client.post(
                f"/api/v1/queues/{tid}/seat",
                headers=auth_headers(token),
                json={"table_id": table_id},
            )
            for tid in ticket_ids
        ]
    )
    statuses = [r.status_code for r in results]
    assert statuses.count(200) == 1, f"Expected exactly 1 winner, got statuses: {statuses}"
    assert statuses.count(409) == 4

    active_assignments = await db_session.scalar(
        select(func.count(TableAssignment.id)).where(
            TableAssignment.table_id == table_id,
            TableAssignment.status == TableAssignmentStatus.ACTIVE,
        )
    )
    assert active_assignments == 1
