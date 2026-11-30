from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import update

from app.models.queue import QueueTicket
from app.tasks.expiration import expire_stale_tickets_once
from app.utils.time import utc_now
from tests.conftest import auth_headers, register_owner_with_business


@pytest.mark.asyncio
async def test_qr_lifecycle_queue_transitions_customer_tracking_and_expiration(client, db_session):
    owner = await register_owner_with_business(
        client, email="queue@cafe.com", business_name="Queue Cafe"
    )
    token = owner["tokens"]["access_token"]
    store_id = owner["onboarding"]["store_id"]

    # 1. Inspect QR code — never returns token_hash
    qr_resp = await client.get(f"/api/v1/stores/{store_id}/qr-code", headers=auth_headers(token))
    assert qr_resp.status_code == 200
    qr_data = qr_resp.json()["data"]
    assert "token_hash" not in qr_data
    old_qr_token = qr_data["public_url"].rsplit("/", 1)[-1]

    # Resolve public QR token
    pub_qr = await client.get(f"/api/v1/public/qr/{old_qr_token}")
    assert pub_qr.status_code == 200
    assert pub_qr.json()["data"]["accepting_queue"] is True
    assert "store_id" not in pub_qr.json()["data"]

    # Regenerate QR -> old token must be rejected!
    regen = await client.post(
        f"/api/v1/stores/{store_id}/qr-code/regenerate", headers=auth_headers(token)
    )
    assert regen.status_code == 200
    new_qr_token = regen.json()["data"]["public_url"].rsplit("/", 1)[-1]
    assert new_qr_token != old_qr_token

    assert (await client.get(f"/api/v1/public/qr/{old_qr_token}")).status_code == 404
    assert (await client.get(f"/api/v1/public/qr/{new_qr_token}")).status_code == 200

    # Create a table for seating
    tbl = await client.post(
        f"/api/v1/stores/{store_id}/tables",
        headers=auth_headers(token),
        json={"table_number": "Table 01", "capacity": 4, "zone": "Window"},
    )
    assert tbl.status_code == 201
    table_id = tbl.json()["data"]["id"]

    # 2. Customer joins via QR without authentication
    join_resp = await client.post(
        "/api/v1/queues/join",
        json={
            "qr_token": new_qr_token,
            "customer_name": "Maya Lin",
            "country_code": "+1",
            "customer_phone": "415-555-0188",
            "party_size": 3,
        },
    )
    assert join_resp.status_code == 201, join_resp.text
    join_data = join_resp.json()["data"]
    ticket_id = join_data["ticket"]["id"]
    tracking_token = join_data["tracking_token"]
    assert join_data["ticket"]["queue_number"].endswith("-001")

    # Customer tracking hides phone number & internal token hashes
    track = await client.get(f"/api/v1/public/queue/{tracking_token}")
    assert track.status_code == 200
    track_data = track.json()["data"]
    assert "customer_phone" not in track_data
    assert "tracking_token_hash" not in track_data
    assert track_data["status"] == "WAITING"
    assert track_data["groups_ahead"] == 0

    # 3. Invalid transition: WAITING -> SEATED directly must fail with 409 INVALID_QUEUE_TRANSITION
    bad_seat = await client.post(
        f"/api/v1/queues/{ticket_id}/seat",
        headers=auth_headers(token),
        json={"table_id": table_id},
    )
    assert bad_seat.status_code == 409
    assert bad_seat.json()["error"]["code"] == "INVALID_QUEUE_TRANSITION"

    # 4. WAITING -> NOTIFIED -> SKIPPED -> RECALLED (NOTIFIED) -> REQUEUED (WAITING) -> NOTIFIED -> SEATED
    notified = await client.post(
        f"/api/v1/queues/{ticket_id}/notify", headers=auth_headers(token), json={}
    )
    assert notified.status_code == 200
    assert notified.json()["data"]["status"] == "NOTIFIED"
    assert notified.json()["data"]["notification_attempts"] == 1

    # Customer acknowledges table-ready
    ack = await client.post(f"/api/v1/public/queue/{tracking_token}/acknowledge")
    assert ack.status_code == 200
    assert ack.json()["data"]["customer_acknowledged"] is True

    skipped = await client.post(
        f"/api/v1/queues/{ticket_id}/skip", headers=auth_headers(token), json={"reason": "Late"}
    )
    assert skipped.status_code == 200
    assert skipped.json()["data"]["status"] == "SKIPPED"

    recalled = await client.post(f"/api/v1/queues/{ticket_id}/recall", headers=auth_headers(token))
    assert recalled.status_code == 200
    assert recalled.json()["data"]["status"] == "NOTIFIED"
    assert recalled.json()["data"]["notification_attempts"] == 2

    requeued = await client.post(f"/api/v1/queues/{ticket_id}/requeue", headers=auth_headers(token))
    assert requeued.status_code == 200
    assert requeued.json()["data"]["status"] == "WAITING"

    notified2 = await client.post(
        f"/api/v1/queues/{ticket_id}/notify", headers=auth_headers(token), json={}
    )
    assert notified2.status_code == 200

    seated = await client.post(
        f"/api/v1/queues/{ticket_id}/seat",
        headers=auth_headers(token),
        json={"table_id": table_id},
    )
    assert seated.status_code == 200
    assert seated.json()["data"]["status"] == "SEATED"
    assert seated.json()["data"]["assigned_table_id"] == table_id

    # Terminal state rejects further transitions
    after_terminal = await client.post(
        f"/api/v1/queues/{ticket_id}/cancel", headers=auth_headers(token)
    )
    assert after_terminal.status_code == 409
    assert after_terminal.json()["error"]["code"] == "INVALID_QUEUE_TRANSITION"

    # Activity history recorded every step
    events = await client.get(f"/api/v1/queues/{ticket_id}/events", headers=auth_headers(token))
    assert events.status_code == 200
    event_types = [e["event_type"] for e in events.json()["data"]]
    assert event_types == [
        "JOINED",
        "NOTIFIED",
        "ACKNOWLEDGED",
        "SKIPPED",
        "RECALLED",
        "REQUEUED",
        "NOTIFIED",
        "SEATED",
    ]

    # 5. Customer self-cancellation & policy check
    join2 = await client.post(
        "/api/v1/queues/join",
        json={"qr_token": new_qr_token, "customer_phone": "415-555-0190", "party_size": 2},
    )
    assert join2.status_code == 201
    tok2 = join2.json()["data"]["tracking_token"]

    # Disable customer cancellation in store settings -> customer cancel must return 403
    await client.patch(
        f"/api/v1/stores/{store_id}/settings",
        headers=auth_headers(token),
        json={"allow_customer_cancellation": False},
    )
    deny_cancel = await client.post(f"/api/v1/public/queue/{tok2}/cancel")
    assert deny_cancel.status_code == 403

    # Re-enable cancellation -> customer cancel succeeds
    await client.patch(
        f"/api/v1/stores/{store_id}/settings",
        headers=auth_headers(token),
        json={"allow_customer_cancellation": True},
    )
    allow_cancel = await client.post(f"/api/v1/public/queue/{tok2}/cancel")
    assert allow_cancel.status_code == 200
    assert allow_cancel.json()["data"]["status"] == "CANCELLED"

    # 6. Background expiration worker (not triggered by reads!)
    join3 = await client.post(
        "/api/v1/queues/join",
        json={"qr_token": new_qr_token, "customer_phone": "415-555-0191", "party_size": 2},
    )
    t3_id = join3.json()["data"]["ticket"]["id"]
    t3_tok = join3.json()["data"]["tracking_token"]
    await client.post(f"/api/v1/queues/{t3_id}/notify", headers=auth_headers(token), json={})

    # Backdate notified_at past store's 15-min auto_expire_minutes
    await db_session.execute(
        update(QueueTicket)
        .where(QueueTicket.id == t3_id)
        .values(notified_at=utc_now() - timedelta(minutes=30))
    )
    await db_session.commit()

    # Reading ticket does NOT expire it
    still_notified = await client.get(f"/api/v1/public/queue/{t3_tok}")
    assert still_notified.json()["data"]["status"] == "NOTIFIED"

    # Explicit periodic expiration job expires it cleanly
    expired_count = await expire_stale_tickets_once(db_session)
    assert expired_count == 1
    after_exp = await client.get(f"/api/v1/public/queue/{t3_tok}")
    assert after_exp.json()["data"]["status"] == "EXPIRED"


@pytest.mark.asyncio
async def test_concurrent_queue_joins_generate_unique_sequential_numbers(client):
    owner = await register_owner_with_business(
        client, email="concurrency@cafe.com", business_name="Busy Bistro"
    )
    token = owner["tokens"]["access_token"]
    store_id = owner["onboarding"]["store_id"]
    qr_resp = await client.get(f"/api/v1/stores/{store_id}/qr-code", headers=auth_headers(token))
    qr_token = qr_resp.json()["data"]["public_url"].rsplit("/", 1)[-1]

    async def _join(idx: int):
        return await client.post(
            "/api/v1/queues/join",
            json={
                "qr_token": qr_token,
                "customer_name": f"Guest {idx}",
                "customer_phone": f"415-555-{1000 + idx}",
                "party_size": (idx % 4) + 1,
            },
        )

    responses = await asyncio.gather(*[_join(i) for i in range(12)])
    assert all(r.status_code == 201 for r in responses), [
        r.text for r in responses if r.status_code != 201
    ]
    numbers = [r.json()["data"]["ticket"]["queue_number"] for r in responses]
    assert len(set(numbers)) == 12
    assert sorted(numbers) == [f"{numbers[0].split('-')[0]}-{i:03d}" for i in range(1, 13)]
