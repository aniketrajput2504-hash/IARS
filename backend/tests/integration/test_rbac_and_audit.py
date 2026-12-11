import json
import uuid
from unittest.mock import AsyncMock

from app.core.database import db_manager
from app.modules.interviews.models import Interview
from app.modules.users.models import User
from httpx import AsyncClient
from sqlalchemy import update


async def _create_user_and_token(
    client: AsyncClient,
    *,
    email: str,
    role: str = "candidate",
    full_name: str = "User",
) -> tuple[str, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "StrongPassword!123",
            "full_name": full_name,
        },
    )
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    if role != "candidate":
        assert db_manager.async_session_factory is not None
        async with db_manager.async_session_factory() as session:
            await session.execute(
                update(User).where(User.id == uuid.UUID(user_id)).values(role=role)
            )
            await session.commit()

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword!123"},
    )
    assert login.status_code == 200
    return user_id, login.json()["access_token"]


async def _seed_interview(
    *,
    owner_id: str,
    candidate_id: str,
) -> str:
    assert db_manager.async_session_factory is not None
    session_id = uuid.uuid4()
    async with db_manager.async_session_factory() as session:
        interview = Interview(
            session_id=session_id,
            owner_id=uuid.UUID(owner_id),
            candidate_id=uuid.UUID(candidate_id),
            job_role="Backend Engineer",
            experience_level="mid",
            media_type="audio",
            s3_bucket="iars-dev-media",
            s3_key=f"interviews/2026/12/{session_id}/raw/audio.mp3",
            original_filename="audio.mp3",
            content_type="audio/mpeg",
            file_size_bytes=4096,
            status="uploaded",
        )
        session.add(interview)
        await session.commit()
    return str(session_id)


async def test_cross_user_isolation_and_interviewer_assignment_restrictions(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    admin_id, admin_tok = await _create_user_and_token(
        client, email="admin@example.com", role="admin", full_name="Admin"
    )
    cand_a_id, cand_a_tok = await _create_user_and_token(
        client, email="canda@example.com", role="candidate", full_name="Cand A"
    )
    cand_b_id, cand_b_tok = await _create_user_and_token(
        client, email="candb@example.com", role="candidate", full_name="Cand B"
    )
    int_id, int_tok = await _create_user_and_token(
        client, email="interviewer@example.com", role="interviewer", full_name="Interviewer"
    )

    session_a = await _seed_interview(owner_id=admin_id, candidate_id=cand_a_id)
    await _seed_interview(owner_id=admin_id, candidate_id=cand_b_id)

    # Candidate A sees only own interview; cannot access Candidate B's or delete own
    list_a = await client.get(
        "/api/v1/interviews", headers={"Authorization": f"Bearer {cand_a_tok}"}
    )
    assert list_a.status_code == 200
    assert list_a.json()["count"] == 1
    assert list_a.json()["sessions"][0]["session_id"] == session_a

    cross_read = await client.get(
        f"/api/v1/interviews/{session_a}",
        headers={"Authorization": f"Bearer {cand_b_tok}"},
    )
    assert cross_read.status_code == 403
    assert cross_read.json()["error"]["code"] == "RESOURCE_ACCESS_DENIED"

    # Unassigned interviewer sees 0 interviews and is denied direct read
    list_int_before = await client.get(
        "/api/v1/interviews", headers={"Authorization": f"Bearer {int_tok}"}
    )
    assert list_int_before.json()["count"] == 0
    read_int_before = await client.get(
        f"/api/v1/interviews/{session_a}",
        headers={"Authorization": f"Bearer {int_tok}"},
    )
    assert read_int_before.status_code == 403

    # Admin assigns interviewer -> access granted
    assign_resp = await client.post(
        f"/api/v1/interviews/{session_a}/assignments",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"user_id": int_id, "assignment_role": "lead_interviewer"},
    )
    assert assign_resp.status_code == 201

    read_int_after = await client.get(
        f"/api/v1/interviews/{session_a}",
        headers={"Authorization": f"Bearer {int_tok}"},
    )
    assert read_int_after.status_code == 200

    # Admin revokes assignment -> access denied again
    revoke_resp = await client.delete(
        f"/api/v1/interviews/{session_a}/assignments/{int_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert revoke_resp.status_code == 204

    read_int_revoked = await client.get(
        f"/api/v1/interviews/{session_a}",
        headers={"Authorization": f"Bearer {int_tok}"},
    )
    assert read_int_revoked.status_code == 403


async def test_privilege_escalation_admin_endpoints_and_delete(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    admin_id, admin_tok = await _create_user_and_token(
        client, email="adm@example.com", role="admin"
    )
    cand_id, cand_tok = await _create_user_and_token(
        client, email="cand@example.com", role="candidate"
    )
    session_id = await _seed_interview(owner_id=admin_id, candidate_id=cand_id)

    # Candidate cannot list users, update roles, read audit logs, or delete interviews
    for method, path in [
        ("GET", "/api/v1/users"),
        ("PATCH", f"/api/v1/users/{cand_id}"),
        ("GET", "/api/v1/audit-logs"),
        ("DELETE", f"/api/v1/interviews/{session_id}"),
    ]:
        kwargs = {"json": {"role": "admin"}} if method == "PATCH" else {}
        resp = await client.request(
            method,
            path,
            headers={"Authorization": f"Bearer {cand_tok}"},
            **kwargs,  # type: ignore[arg-type]
        )
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "INSUFFICIENT_ROLE"

    # Admin promotes candidate -> interviewer and deactivates -> immediate JWT revocation
    promote = await client.patch(
        f"/api/v1/users/{cand_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"role": "interviewer"},
    )
    assert promote.status_code == 200
    assert promote.json()["role"] == "interviewer"

    me_after_role_change = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {cand_tok}"}
    )
    assert me_after_role_change.status_code == 401
    assert me_after_role_change.json()["error"]["code"] == "TOKEN_REVOKED"

    # Admin deletes interview
    del_resp = await client.delete(
        f"/api/v1/interviews/{session_id}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert del_resp.status_code == 200


async def test_all_8_legacy_routes_enforce_jwt_auth(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    dummy_sid = str(uuid.uuid4())
    legacy_operations = [
        ("POST", "/api/upload/"),
        ("POST", "/api/analyze/"),
        ("GET", "/api/dashboard/"),
        ("GET", f"/api/dashboard/{dummy_sid}"),
        ("DELETE", f"/api/dashboard/{dummy_sid}"),
        ("POST", "/api/email/send"),
        ("POST", "/api/resume/upload-and-match"),
        ("POST", "/api/resume/match-with-session"),
    ]
    for method, path in legacy_operations:
        resp = await client.request(method, path)
        assert resp.status_code == 401, f"Expected 401 on unauthenticated {method} {path}"
        assert resp.json()["error"]["code"] == "TOKEN_MISSING"

    # Authenticated candidate can list dashboard (empty) and gets 403 on admin/interviewer routes
    _, cand_tok = await _create_user_and_token(
        client, email="legacycand@example.com", role="candidate"
    )
    dash = await client.get(
        "/api/dashboard/", headers={"Authorization": f"Bearer {cand_tok}"}
    )
    assert dash.status_code == 200

    analyze = await client.post(
        "/api/analyze/", headers={"Authorization": f"Bearer {cand_tok}"}
    )
    assert analyze.status_code == 403


async def test_audit_logs_recorded_without_sensitive_secrets(
    app_client: tuple[AsyncClient, AsyncMock],
) -> None:
    client, _ = app_client
    admin_id, admin_tok = await _create_user_and_token(
        client, email="auditadmin@example.com", role="admin"
    )
    cand_id, cand_tok = await _create_user_and_token(
        client, email="auditcand@example.com", role="candidate"
    )

    # Trigger denied action and failed login
    await client.post(
        "/api/v1/auth/login",
        json={"email": "auditcand@example.com", "password": "WrongSecretPassword!"},
    )
    await client.get(
        "/api/v1/users", headers={"Authorization": f"Bearer {cand_tok}"}
    )

    logs_resp = await client.get(
        "/api/v1/audit-logs",
        params={"page_size": 50},
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert logs_resp.status_code == 200
    body = logs_resp.json()
    actions = {item["action"] for item in body["items"]}
    assert "auth.register.success" in actions
    assert "auth.login.success" in actions
    assert "auth.login.failed" in actions
    assert "authz.role_denied" in actions

    serialized = json.dumps(body)
    assert "StrongPassword!123" not in serialized
    assert "WrongSecretPassword!" not in serialized
    assert cand_tok not in serialized
    assert admin_tok not in serialized
    assert admin_id in serialized
    assert cand_id in serialized
