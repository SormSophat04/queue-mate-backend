from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pywebpush import WebPushException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app
from app.models.enums import NotificationDeliveryStatus, QueueStatus
from app.models.notification import Notification, PushSubscription
from app.models.queue import QueueTicket
from app.notifications.webpush import deliver_notification_in_session
from scripts.seed import seed_database
from tests.conftest import (
    auth_headers,
    create_superuser_and_login,
    register_owner_with_business,
)


@pytest.mark.asyncio
async def test_web_push_registration_delivery_and_expired_cleanup(client, db_session):
    owner = await register_owner_with_business(
        client, email="push@cafe.com", business_name="Push Cafe"
    )
    token = owner["tokens"]["access_token"]
    store_id = owner["onboarding"]["store_id"]
    qr_resp = await client.get(f"/api/v1/stores/{store_id}/qr-code", headers=auth_headers(token))
    qr_token = qr_resp.json()["data"]["public_url"].rsplit("/", 1)[-1]

    join = await client.post(
        "/api/v1/queues/join",
        json={"qr_token": qr_token, "customer_phone": "415-555-0301", "party_size": 2},
    )
    ticket_id = join.json()["data"]["ticket"]["id"]
    tracking_token = join.json()["data"]["tracking_token"]

    # Register push subscription (secrets must not be echoed back)
    sub_resp = await client.post(
        f"/api/v1/public/queue/{tracking_token}/push-subscription",
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/example-sub-1",
            "keys": {
                "p256dh": "BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFg",
                "auth": "tBHItJI5svbpez7KI4CCXg",
            },
            "sound_enabled": True,
        },
    )
    assert sub_resp.status_code == 200
    sub_data = sub_resp.json()["data"]
    assert sub_data["subscribed"] is True
    assert "p256dh" not in sub_data
    assert "auth" not in sub_data

    # Notify ticket — mock synchronous webpush success
    with patch("app.notifications.webpush.schedule_push_delivery"):
        notify = await client.post(
            f"/api/v1/queues/{ticket_id}/notify", headers=auth_headers(token), json={}
        )
    assert notify.status_code == 200

    ntf = await db_session.scalar(
        select(Notification)
        .where(Notification.queue_ticket_id == ticket_id)
        .order_by(Notification.created_at.desc())
        .limit(1)
    )
    assert ntf is not None

    with patch("app.notifications.webpush._send_webpush_sync") as mock_send:
        await deliver_notification_in_session(
            db_session, ntf.id, {"title": ntf.title, "body": ntf.body}
        )
        assert mock_send.called

    await db_session.refresh(ntf)
    assert ntf.delivery_status == NotificationDeliveryStatus.DELIVERED

    # Simulate HTTP 410 Gone expired subscription on recall -> subscription deactivated, ticket stays NOTIFIED!
    with patch("app.notifications.webpush.schedule_push_delivery"):
        recall = await client.post(
            f"/api/v1/queues/{ticket_id}/recall", headers=auth_headers(token)
        )
    assert recall.status_code == 200

    recall_ntf = await db_session.scalar(
        select(Notification)
        .where(Notification.queue_ticket_id == ticket_id)
        .order_by(Notification.created_at.desc())
        .limit(1)
    )
    assert recall_ntf is not None

    gone_exc = WebPushException("Gone", response=SimpleNamespace(status_code=410, text="Gone"))
    with patch("app.notifications.webpush._send_webpush_sync", side_effect=gone_exc):
        await deliver_notification_in_session(
            db_session, recall_ntf.id, {"title": recall_ntf.title}
        )

    await db_session.refresh(recall_ntf)
    assert recall_ntf.delivery_status == NotificationDeliveryStatus.FAILED

    push_sub = await db_session.scalar(
        select(PushSubscription).where(
            PushSubscription.endpoint == "https://fcm.googleapis.com/fcm/send/example-sub-1"
        )
    )
    assert push_sub is not None and push_sub.is_active is False

    # Committed queue status change was NEVER rolled back despite push failure
    ticket_row = await db_session.get(QueueTicket, ticket_id)
    assert ticket_row is not None and ticket_row.status == QueueStatus.NOTIFIED

    # Notification history endpoint works
    ntf_list = await client.get(
        f"/api/v1/stores/{store_id}/notifications", headers=auth_headers(token)
    )
    assert ntf_list.status_code == 200
    assert len(ntf_list.json()["data"]) >= 2

    # Unsubscribe endpoint works
    unsub = await client.delete(f"/api/v1/public/queue/{tracking_token}/push-subscription")
    assert unsub.status_code == 200
    assert unsub.json()["data"]["subscribed"] is False


@pytest.mark.asyncio
async def test_analytics_and_audit_logs_use_real_database_data(client, db_session):
    _, admin_token = await create_superuser_and_login(db_session, client)
    owner = await register_owner_with_business(
        client, email="analytics@cafe.com", business_name="Metrics Cafe"
    )
    token = owner["tokens"]["access_token"]
    biz_id = owner["onboarding"]["business_id"]
    store_id = owner["onboarding"]["store_id"]

    # Create 2 tickets: 1 seated, 1 cancelled
    j1 = await client.post(
        "/api/v1/queues/join",
        headers=auth_headers(token),
        json={"store_id": store_id, "customer_phone": "415-555-0401", "party_size": 4},
    )
    t1 = j1.json()["data"]["ticket"]["id"]
    await client.post(f"/api/v1/queues/{t1}/notify", headers=auth_headers(token), json={})
    await client.post(f"/api/v1/queues/{t1}/seat", headers=auth_headers(token), json={})

    j2 = await client.post(
        "/api/v1/queues/join",
        headers=auth_headers(token),
        json={"store_id": store_id, "customer_phone": "415-555-0402", "party_size": 2},
    )
    t2 = j2.json()["data"]["ticket"]["id"]
    await client.post(f"/api/v1/queues/{t2}/cancel", headers=auth_headers(token), json={})

    # Store analytics
    st_an = await client.get(f"/api/v1/analytics/stores/{store_id}", headers=auth_headers(token))
    assert st_an.status_code == 200
    st_data = st_an.json()["data"]
    assert st_data["queue_volume"] == 2
    assert st_data["customers_served"] == 1
    assert st_data["cancelled_count"] == 1
    assert st_data["completion_rate"] == 50.0
    assert st_data["average_party_size"] == 3.0

    # Real-time queue analytics & peak hours
    rt = await client.get(f"/api/v1/analytics/stores/{store_id}/queue", headers=auth_headers(token))
    assert rt.status_code == 200
    assert rt.json()["data"]["seated_today"] == 1
    assert rt.json()["data"]["cancelled_today"] == 1

    peak = await client.get(
        f"/api/v1/analytics/stores/{store_id}/peak-hours", headers=auth_headers(token)
    )
    assert peak.status_code == 200
    assert sum(p["tickets"] for p in peak.json()["data"]) == 2

    # Business analytics
    biz_an = await client.get(
        f"/api/v1/analytics/business?business_id={biz_id}", headers=auth_headers(token)
    )
    assert biz_an.status_code == 200
    assert biz_an.json()["data"]["total_tickets"] == 2
    assert biz_an.json()["data"]["customers_served"] == 1

    # Platform analytics (Super Admin)
    plat_an = await client.get("/api/v1/analytics/platform", headers=auth_headers(admin_token))
    assert plat_an.status_code == 200
    assert plat_an.json()["data"]["total_businesses"] == 1
    assert plat_an.json()["data"]["total_queue_tickets"] == 2
    assert plat_an.json()["data"]["total_customers_served"] == 1

    # Audit logs recorded operations and respect tenant isolation
    logs = await client.get("/api/v1/audit-logs", headers=auth_headers(token))
    assert logs.status_code == 200
    actions = {row["action"] for row in logs.json()["data"]}
    assert "QUEUE_TICKET_NOTIFIED" in actions
    assert "QUEUE_TICKET_SEATED" in actions


@pytest.mark.asyncio
async def test_database_constraints_rollback_and_idempotent_seed(db_session):
    # Foreign key integrity + transaction rollback check
    import uuid
    from datetime import date

    bad_ticket = QueueTicket(
        store_id=uuid.uuid4(),  # non-existent store_id
        queue_date=date.today(),
        queue_number="X-999",
        party_size=2,
        tracking_token_hash="0" * 64,
    )
    db_session.add(bad_ticket)
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()

    # Running seed_database twice must be completely idempotent
    await seed_database(with_demo=True)
    await seed_database(with_demo=True)


@pytest.mark.asyncio
async def test_websocket_auth_rejection_and_live_delivery():
    """Verify store & customer WebSocket authentication, snapshot, and live event push."""
    import asyncio

    from app.db.session import dispose_engine

    # Release asyncpg pool from pytest's loop before TestClient spins up its portal loop
    await dispose_engine()

    def _run_ws_checks() -> None:
        with TestClient(app) as sync_client:
            reg = sync_client.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "WS Owner",
                    "email": "ws@cafe.com",
                    "password": "StrongPassword123!",
                    "business_name": "Realtime Cafe",
                },
            )
            assert reg.status_code == 201
            token = reg.json()["data"]["tokens"]["access_token"]
            store_id = reg.json()["data"]["onboarding"]["store_id"]

            # Unauthenticated store WebSocket rejected
            with (
                pytest.raises(WebSocketDisconnect),
                sync_client.websocket_connect(f"/ws/v1/stores/{store_id}") as ws,
            ):
                ws.receive_json()

            # Unknown customer tracking token rejected
            with (
                pytest.raises(WebSocketDisconnect),
                sync_client.websocket_connect("/ws/v1/customers/nonexistent-tracking-token") as ws,
            ):
                ws.receive_json()

            # Authorized store socket connects and receives ping/pong + live join event
            with sync_client.websocket_connect(
                f"/ws/v1/stores/{store_id}?token={token}"
            ) as store_ws:
                hello = store_ws.receive_json()
                assert hello["event"] == "connection.established"
                store_ws.send_text("ping")
                assert store_ws.receive_json()["event"] == "pong"

                join_res = sync_client.post(
                    "/api/v1/queues/join",
                    headers=auth_headers(token),
                    json={
                        "store_id": store_id,
                        "customer_phone": "415-555-0500",
                        "party_size": 2,
                    },
                )
                assert join_res.status_code == 201
                tracking_token = join_res.json()["data"]["tracking_token"]
                ticket_id = join_res.json()["data"]["ticket"]["id"]

                joined_evt = store_ws.receive_json()
                assert joined_evt["event"] == "queue.customer_joined"
                assert joined_evt["data"]["id"] == ticket_id

                # Customer socket connects, gets initial snapshot, and receives table_ready event
                with sync_client.websocket_connect(f"/ws/v1/customers/{tracking_token}") as cust_ws:
                    snap = cust_ws.receive_json()
                    assert snap["event"] == "queue.snapshot"
                    assert snap["data"]["status"] == "WAITING"

                    sync_client.post(
                        f"/api/v1/queues/{ticket_id}/notify",
                        headers=auth_headers(token),
                        json={},
                    )
                    ready_evt = cust_ws.receive_json()
                    assert ready_evt["event"] == "queue.table_ready"
                    assert ready_evt["data"]["status"] == "NOTIFIED"

    await asyncio.to_thread(_run_ws_checks)
    # TestClient lifespan already disposes engine on exit; ensure clean state for subsequent tests
    await dispose_engine()


@pytest.mark.asyncio
async def test_reserve_table_emits_table_ready_push_and_allows_post_ready_push_registration(
    client, db_session
):
    """Reserve & Notify must emit queue.table_ready + push notification, and NOTIFIED tickets can still enable push."""
    owner = await register_owner_with_business(
        client, email="reserve-alert@cafe.com", business_name="Reserve Alert Cafe"
    )
    token = owner["tokens"]["access_token"]
    store_id = owner["onboarding"]["store_id"]

    qr_resp = await client.get(f"/api/v1/stores/{store_id}/qr-code", headers=auth_headers(token))
    qr_token = qr_resp.json()["data"]["public_url"].rsplit("/", 1)[-1]

    table_resp = await client.post(
        f"/api/v1/stores/{store_id}/tables",
        headers=auth_headers(token),
        json={"table_number": "T-12", "capacity": 4, "zone": "Patio", "status": "AVAILABLE"},
    )
    assert table_resp.status_code == 201
    table_id = table_resp.json()["data"]["id"]

    join = await client.post(
        "/api/v1/queues/join",
        json={"qr_token": qr_token, "customer_phone": "415-555-0899", "party_size": 2},
    )
    assert join.status_code == 201
    ticket_id = join.json()["data"]["ticket"]["id"]
    tracking_token = join.json()["data"]["tracking_token"]

    # Before subscribing, default sound_enabled follows store settings (True)
    initial_status = await client.get(f"/api/v1/public/queue/{tracking_token}")
    assert initial_status.status_code == 200
    assert initial_status.json()["data"]["sound_enabled"] is True

    # Staff reserves table via Tables -> Reserve & Notify
    with (
        patch("app.services.table_service.schedule_push_delivery") as mock_push,
        patch(
            "app.services.table_service.ws_manager.publish_customer_event"
        ) as mock_ws_customer,
    ):
        reserve = await client.post(
            f"/api/v1/tables/{table_id}/assign",
            headers=auth_headers(token),
            json={"queue_ticket_id": ticket_id, "mode": "RESERVE"},
        )
    assert reserve.status_code == 200
    assert mock_push.called
    assert mock_ws_customer.called
    ws_event_name = mock_ws_customer.call_args.args[1]
    ws_payload = mock_ws_customer.call_args.args[2]
    assert ws_event_name == "queue.table_ready"
    assert ws_payload["status"] == "NOTIFIED"
    assert ws_payload["table_number"] == "T-12"
    assert "notified_at" in ws_payload
    assert ws_payload["tag"].startswith("queuemate-ready-")

    # Notification log entry was created for Reserve & Notify
    pushed_ntf_id = mock_push.call_args.args[0]
    ntf = await db_session.get(Notification, pushed_ntf_id)
    assert ntf is not None
    assert str(ntf.queue_ticket_id) == ticket_id
    assert ntf.notification_type.value == "TABLE_READY"

    # Customer can still register push subscription AFTER table is already NOTIFIED
    sub_resp = await client.post(
        f"/api/v1/public/queue/{tracking_token}/push-subscription",
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/post-ready-sub",
            "keys": {
                "p256dh": "BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFg",
                "auth": "tBHItJI5svbpez7KI4CCXg",
            },
            "sound_enabled": True,
        },
    )
    assert sub_resp.status_code == 200
    assert sub_resp.json()["data"]["subscribed"] is True
    assert sub_resp.json()["data"]["sound_enabled"] is True
