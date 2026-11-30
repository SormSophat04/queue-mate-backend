from __future__ import annotations

import pytest

from tests.conftest import auth_headers


@pytest.mark.asyncio
async def test_full_auth_lifecycle_and_refresh_reuse_detection(client):
    # 1. Register user + business onboarding
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Elena Vasquez",
            "email": "elena@brewandbean.com",
            "password": "StrongPassword123!",
            "phone_number": "+1 415-555-0101",
            "business_name": "Brew & Bean Test",
        },
    )
    assert reg.status_code == 201, reg.text
    body = reg.json()["data"]
    assert body["user"]["email"] == "elena@brewandbean.com"
    assert "hashed_password" not in body["user"]
    assert body["user"]["primary_role"] == "BUSINESS_OWNER"
    assert body["onboarding"]["business_id"]
    assert body["onboarding"]["store_id"]
    verify_token = body["onboarding"]["email_verification_token"]

    # 2. Duplicate registration rejected
    dup = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Duplicate",
            "email": "elena@brewandbean.com",
            "password": "StrongPassword123!",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"

    # 3. Verify email
    verify = await client.post("/api/v1/auth/verify-email", json={"token": verify_token})
    assert verify.status_code == 200

    # 4. Invalid login rejected
    bad_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "elena@brewandbean.com", "password": "WrongPassword!"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # 5. Valid login + /me
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "elena@brewandbean.com", "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    tokens = login.json()["data"]["tokens"]
    access_token = tokens["access_token"]
    refresh_1 = tokens["refresh_token"]

    me = await client.get("/api/v1/auth/me", headers=auth_headers(access_token))
    assert me.status_code == 200
    assert me.json()["data"]["is_verified"] is True

    # 6. Refresh token rotation
    ref = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert ref.status_code == 200
    refresh_2 = ref.json()["data"]["refresh_token"]
    assert refresh_2 != refresh_1

    # 7. Replay/reuse of old refresh_1 revokes the entire token family!
    replay = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"

    # Even refresh_2 (from the compromised family) must now be rejected
    after_replay = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_2})
    assert after_replay.status_code == 401


@pytest.mark.asyncio
async def test_password_change_forgot_reset_logout_and_deactivation(client):
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Jordan Rivera",
            "email": "jordan@bistro.com",
            "password": "InitialPassword123!",
        },
    )
    assert reg.status_code == 201
    tokens = reg.json()["data"]["tokens"]

    # Change password
    chg = await client.post(
        "/api/v1/auth/change-password",
        headers=auth_headers(tokens["access_token"]),
        json={"current_password": "InitialPassword123!", "new_password": "UpdatedPassword456!"},
    )
    assert chg.status_code == 200

    # Old refresh token must be revoked after password change
    old_ref = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert old_ref.status_code == 401

    # Forgot + Reset password flow
    forgot = await client.post("/api/v1/auth/forgot-password", json={"email": "jordan@bistro.com"})
    assert forgot.status_code == 200
    reset_tok = forgot.json()["data"]["reset_token"]

    reset = await client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_tok, "new_password": "ResetPassword789!"},
    )
    assert reset.status_code == 200

    # Login with reset password
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "jordan@bistro.com", "password": "ResetPassword789!"},
    )
    assert login.status_code == 200
    new_access = login.json()["data"]["tokens"]["access_token"]
    new_refresh = login.json()["data"]["tokens"]["refresh_token"]

    # Logout revokes refresh token
    logout = await client.post(
        "/api/v1/auth/logout",
        headers=auth_headers(new_access),
        json={"refresh_token": new_refresh},
    )
    assert logout.status_code == 200
    after_logout = await client.post("/api/v1/auth/refresh", json={"refresh_token": new_refresh})
    assert after_logout.status_code == 401

    # Deactivate account
    deact = await client.post(
        "/api/v1/auth/deactivate",
        headers=auth_headers(new_access),
        json={"password": "ResetPassword789!"},
    )
    assert deact.status_code == 200

    # Subsequent /me and login rejected
    me_after = await client.get("/api/v1/auth/me", headers=auth_headers(new_access))
    assert me_after.status_code == 401
    login_after = await client.post(
        "/api/v1/auth/login",
        json={"email": "jordan@bistro.com", "password": "ResetPassword789!"},
    )
    assert login_after.status_code == 401


@pytest.mark.asyncio
async def test_login_rate_limiting_blocks_brute_force(client):
    for _ in range(10):
        resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "bruteforce@example.com", "password": "wrong"},
        )
        assert resp.status_code == 401

    blocked = await client.post(
        "/api/v1/auth/login",
        json={"email": "bruteforce@example.com", "password": "wrong"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert "Retry-After" in blocked.headers
