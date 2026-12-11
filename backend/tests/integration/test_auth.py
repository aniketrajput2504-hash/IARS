from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import jwt
from app.core.config import get_settings
from app.core.database import db_manager
from app.modules.users.models import User
from httpx import AsyncClient
from sqlalchemy import update


async def _register_and_login(
    client: AsyncClient,
    email: str = "candidate1@example.com",
    password: str = "SecurePassword!123",
    full_name: str = "Candidate One",
) -> tuple[dict, str, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": full_name},
    )
    assert reg.status_code == 201
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email.upper(), "password": password},
    )
    assert login.status_code == 200
    refresh_cookie = login.cookies.get("refresh_token")
    assert refresh_cookie is not None
    return login.json(), login.json()["access_token"], refresh_cookie


async def test_register_email_normalization_and_duplicate_conflict(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    r1 = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "  Alice.Doe@Example.COM ",
            "password": "StrongPassword!123",
            "full_name": "Alice Doe",
        },
    )
    assert r1.status_code == 201
    data = r1.json()
    assert data["email"] == "alice.doe@example.com"
    assert data["role"] == "candidate"
    assert "password" not in data
    assert "password_hash" not in data

    r2 = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice.doe@example.com",
            "password": "AnotherStrongPassword!1",
            "full_name": "Alice Duplicate",
        },
    )
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "EMAIL_ALREADY_EXISTS"


async def test_register_forbids_privileged_role_selection(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "attacker@example.com",
            "password": "StrongPassword!123",
            "full_name": "Attacker",
            "role": "admin",
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_login_incorrect_password_and_missing_auth_header(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    await _register_and_login(client, email="bob@example.com")

    bad_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.com", "password": "WrongPassword!999"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["error"]["code"] == "INVALID_CREDENTIALS"

    no_auth = await client.get("/api/v1/auth/me")
    assert no_auth.status_code == 401
    assert no_auth.json()["error"]["code"] == "TOKEN_MISSING"


async def test_expired_tampered_and_wrong_claims_jwt_rejected_on_api(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    login_data, token, _ = await _register_and_login(client, email="jwtcheck@example.com")
    user_id = login_data["user"]["id"]
    cfg = get_settings()

    me_ok = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_ok.status_code == 200

    tampered = token[:-5] + "aaaaa"
    r_tampered = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {tampered}"}
    )
    assert r_tampered.status_code == 401

    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": user_id,
            "role": "candidate",
            "type": "access",
            "jti": "expired-jti",
            "iss": cfg.jwt_issuer,
            "aud": cfg.jwt_audience,
            "iat": int((now - timedelta(minutes=20)).timestamp()),
            "exp": int((now - timedelta(minutes=1)).timestamp()),
        },
        cfg.jwt_secret_key,
        algorithm="HS256",
    )
    r_expired = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}
    )
    assert r_expired.status_code == 401
    assert r_expired.json()["error"]["code"] == "TOKEN_EXPIRED"

    wrong_aud = jwt.encode(
        {
            "sub": user_id,
            "role": "candidate",
            "type": "access",
            "jti": "aud-jti",
            "iss": cfg.jwt_issuer,
            "aud": "wrong-aud",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        cfg.jwt_secret_key,
        algorithm="HS256",
    )
    r_aud = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {wrong_aud}"}
    )
    assert r_aud.status_code == 401


async def test_refresh_rotation_and_reuse_detection_revokes_family(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    _, _, refresh_1 = await _register_and_login(client, email="rotate@example.com")

    # Normal rotation
    client.cookies.clear()
    r1 = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert r1.status_code == 200
    refresh_2 = r1.cookies.get("refresh_token")
    assert refresh_2 is not None and refresh_2 != refresh_1

    # Replay old rotated refresh_1 -> triggers family revocation
    client.cookies.clear()
    reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert reuse.status_code == 401
    assert "reuse" in reuse.json()["error"]["message"].lower()

    # Subsequent refresh with refresh_2 must now ALSO fail because family was revoked
    client.cookies.clear()
    r2_after_reuse = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": refresh_2}
    )
    assert r2_after_reuse.status_code == 401


async def test_logout_revokes_access_jti_and_refresh_family(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    _, access_token, refresh_token = await _register_and_login(
        client, email="logout@example.com"
    )

    logout_resp = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"refresh_token": refresh_token},
    )
    assert logout_resp.status_code == 204

    # Access token JTI is now denylisted in Redis
    me_after = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    assert me_after.status_code == 401
    assert me_after.json()["error"]["code"] == "TOKEN_REVOKED"

    # Refresh token is revoked in DB
    client.cookies.clear()
    refresh_after = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": refresh_token}
    )
    assert refresh_after.status_code == 401


async def test_disabled_account_rejected_on_login_and_existing_token(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    login_data, access_token, _ = await _register_and_login(
        client, email="disabled@example.com"
    )
    user_id = login_data["user"]["id"]

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        import uuid

        await session.execute(
            update(User).where(User.id == uuid.UUID(user_id)).values(is_active=False)
        )
        await session.commit()

    me_resp = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    assert me_resp.status_code == 403
    assert me_resp.json()["error"]["code"] == "ACCOUNT_INACTIVE"

    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "disabled@example.com", "password": "SecurePassword!123"},
    )
    assert login_resp.status_code == 403
    assert login_resp.json()["error"]["code"] == "ACCOUNT_INACTIVE"


async def test_login_rate_limiting_enforced(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    for _ in range(5):
        resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "ratelimit@example.com", "password": "wrong"},
        )
        assert resp.status_code == 401

    limited = await client.post(
        "/api/v1/auth/login",
        json={"email": "ratelimit@example.com", "password": "wrong"},
    )
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert "Retry-After" in limited.headers
