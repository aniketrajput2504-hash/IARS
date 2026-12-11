import uuid
from unittest.mock import AsyncMock

import pytest
from app.core.database import db_manager
from app.modules.interviews.models import Interview
from app.modules.users.models import User
from httpx import AsyncClient
from sqlalchemy import select, update
from tests.conftest import FakeBotoS3Client

VALID_MP3_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 128
VALID_MP4_BYTES = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 128


async def _register_user(
    client: AsyncClient,
    *,
    email: str,
    role: str = "candidate",
    full_name: str = "Test User",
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


async def test_multipart_interview_upload_and_db_persistence(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
) -> None:
    client, _ = app_client
    cand_id, cand_tok = await _register_user(client, email="upload1@example.com")

    resp = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("interview.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        data={"job_role": "Backend Engineer", "experience_level": "senior"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "uploaded"
    assert body["file_size_bytes"] == len(VALID_MP3_BYTES)
    assert body["s3_key"].startswith("interviews/")
    assert ("iars-test-media", body["s3_key"]) in fake_s3_client.objects

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        row = await session.scalar(
            select(Interview).where(Interview.session_id == uuid.UUID(body["session_id"]))
        )
        assert row is not None
        assert str(row.owner_id) == cand_id
        assert row.status == "uploaded"
        assert row.file_sha256 is not None


async def test_presign_and_confirm_workflow_with_missing_and_duplicate_checks(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
) -> None:
    client, _ = app_client
    _, cand_tok = await _register_user(client, email="presign@example.com")

    presign = await client.post(
        "/api/v1/interviews/presign",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={
            "filename": "candidate_video.mp4",
            "content_type": "video/mp4",
            "file_size_bytes": len(VALID_MP4_BYTES),
            "job_role": "Platform Engineer",
            "experience_level": "mid",
        },
    )
    assert presign.status_code == 201
    p_data = presign.json()
    assert p_data["status"] == "pending_upload"
    session_id = p_data["session_id"]
    s3_key = p_data["s3_key"]

    # Confirm before object is uploaded -> 404 STORAGE_OBJECT_NOT_FOUND
    missing = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={"session_id": session_id},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "STORAGE_OBJECT_NOT_FOUND"

    # Simulate direct client PUT to S3
    fake_s3_client.put_object("iars-test-media", s3_key, VALID_MP4_BYTES, "video/mp4")

    confirm = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={"session_id": session_id},
    )
    assert confirm.status_code == 200
    assert confirm.json()["status"] == "uploaded"

    # Duplicate confirmation rejected with 409
    dup = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={"session_id": session_id},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "UPLOAD_ALREADY_CONFIRMED"


async def test_invalid_file_oversized_and_spoofed_magic_bytes_rejected(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
) -> None:
    client, _ = app_client
    _, cand_tok = await _register_user(client, email="validation@example.com")

    bad_ext = await client.post(
        "/api/v1/interviews/presign",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={
            "filename": "script.py",
            "content_type": "text/plain",
            "file_size_bytes": 100,
        },
    )
    assert bad_ext.status_code == 400
    assert bad_ext.json()["error"]["code"] == "INVALID_FILE_TYPE"

    oversized = await client.post(
        "/api/v1/interviews/presign",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={
            "filename": "huge.mp4",
            "content_type": "video/mp4",
            "file_size_bytes": 999 * 1024 * 1024,
        },
    )
    assert oversized.status_code == 400
    assert oversized.json()["error"]["code"] == "FILE_TOO_LARGE"

    # Spoofed PDF uploaded via multipart
    spoof_multipart = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("fake.mp3", b"%PDF-1.7 fake content", "audio/mpeg")},
    )
    assert spoof_multipart.status_code == 400
    assert spoof_multipart.json()["error"]["code"] == "INVALID_MEDIA_SIGNATURE"
    assert len(fake_s3_client.objects) == 0

    # Spoofed bytes uploaded via presigned flow -> rejected & cleaned up on confirm
    spoof_bytes = b"%PDF-1.7 disguised as mp4"
    p = await client.post(
        "/api/v1/interviews/presign",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={
            "filename": "spoof.mp4",
            "content_type": "video/mp4",
            "file_size_bytes": len(spoof_bytes),
        },
    )
    assert p.status_code == 201
    fake_s3_client.put_object("iars-test-media", p.json()["s3_key"], spoof_bytes, "video/mp4")

    confirm_spoof = await client.post(
        "/api/v1/interviews/upload",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={"session_id": p.json()["session_id"]},
    )
    assert confirm_spoof.status_code == 400
    assert confirm_spoof.json()["error"]["code"] == "INVALID_MEDIA_SIGNATURE"
    assert ("iars-test-media", p.json()["s3_key"]) not in fake_s3_client.objects


async def test_crud_pagination_filtering_rbac_and_deletion(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
) -> None:
    client, _ = app_client
    _, admin_tok = await _register_user(client, email="p3admin@example.com", role="admin")
    _, cand_a_tok = await _register_user(client, email="p3canda@example.com")
    _, cand_b_tok = await _register_user(client, email="p3candb@example.com")
    int_id, int_tok = await _register_user(
        client, email="p3int@example.com", role="interviewer"
    )

    # Unauthorized request blocked
    assert (await client.post("/api/v1/interviews/presign", json={})).status_code == 401

    # Candidate A uploads 3 interviews
    created_sids: list[str] = []
    for idx, role_name in enumerate(["Data Engineer", "Backend Engineer", "Backend Engineer"]):
        up = await client.post(
            "/api/v1/interviews/upload",
            headers={"Authorization": f"Bearer {cand_a_tok}"},
            files={"file": (f"rec_{idx}.mp3", VALID_MP3_BYTES, "audio/mpeg")},
            data={"job_role": role_name},
        )
        assert up.status_code == 201
        created_sids.append(up.json()["session_id"])

    # Pagination & filtering
    page1 = await client.get(
        "/api/v1/interviews",
        params={"page": 1, "page_size": 2, "job_role": "Backend Engineer"},
        headers={"Authorization": f"Bearer {cand_a_tok}"},
    )
    assert page1.status_code == 200
    assert page1.json()["total"] == 2
    assert page1.json()["count"] == 2

    target_sid = created_sids[0]

    # Cross-user candidate B cannot read detail, media URL, or confirm
    assert (
        await client.get(
            f"/api/v1/interviews/{target_sid}",
            headers={"Authorization": f"Bearer {cand_b_tok}"},
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/interviews/{target_sid}/media",
            headers={"Authorization": f"Bearer {cand_b_tok}"},
        )
    ).status_code == 403

    # Unassigned interviewer blocked, assigned interviewer allowed media URL
    assert (
        await client.get(
            f"/api/v1/interviews/{target_sid}/media",
            headers={"Authorization": f"Bearer {int_tok}"},
        )
    ).status_code == 403

    assign = await client.post(
        f"/api/v1/interviews/{target_sid}/assignments",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"user_id": int_id, "assignment_role": "panelist"},
    )
    assert assign.status_code == 201

    media_ok = await client.get(
        f"/api/v1/interviews/{target_sid}/media",
        headers={"Authorization": f"Bearer {int_tok}"},
    )
    assert media_ok.status_code == 200
    assert "fake-s3.local" in media_ok.json()["download_url"]

    # Admin deletes interview -> S3 object deleted & subsequent reads/media return 404
    deleted = await client.delete(
        f"/api/v1/interviews/{target_sid}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert deleted.status_code == 200
    assert (
        await client.get(
            f"/api/v1/interviews/{target_sid}",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    ).status_code == 404
    assert (
        await client.get(
            f"/api/v1/interviews/{target_sid}/media",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    ).status_code == 404


async def test_compensating_cleanup_on_s3_presign_and_db_failures(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = app_client
    _, cand_tok = await _register_user(client, email="failure@example.com")

    # 1. S3 presign failure must not leave an orphan pending_upload DB row
    fake_s3_client.fail_presign_put = True
    fail_presign = await client.post(
        "/api/v1/interviews/presign",
        headers={"Authorization": f"Bearer {cand_tok}"},
        json={
            "filename": "rollback.mp3",
            "content_type": "audio/mpeg",
            "file_size_bytes": 100,
        },
    )
    assert fail_presign.status_code == 502
    assert fail_presign.json()["error"]["code"] == "STORAGE_UNAVAILABLE"

    assert db_manager.async_session_factory is not None
    async with db_manager.async_session_factory() as session:
        rows = (await session.scalars(select(Interview))).all()
        assert rows == []

    # 2. DB failure after S3 upload must delete the uploaded S3 object
    fake_s3_client.fail_presign_put = False
    from app.modules.interviews.repository import InterviewRepository

    def _boom(*_args, **_kwargs):
        raise RuntimeError("Simulated PostgreSQL failure")

    monkeypatch.setattr(InterviewRepository, "add", _boom)

    with pytest.raises(RuntimeError, match="Simulated PostgreSQL failure"):
        await client.post(
            "/api/v1/interviews/upload",
            headers={"Authorization": f"Bearer {cand_tok}"},
            files={"file": ("orphan_guard.mp3", VALID_MP3_BYTES, "audio/mpeg")},
        )
    assert len(fake_s3_client.objects) == 0


async def test_legacy_upload_dashboard_and_delete_compatibility(
    app_client: tuple[AsyncClient, AsyncMock],
    fake_s3_client: FakeBotoS3Client,
) -> None:
    client, _ = app_client
    _, admin_tok = await _register_user(client, email="legadmin@example.com", role="admin")
    _, cand_tok = await _register_user(client, email="legcand@example.com")

    # Legacy upload without JWT -> 401
    unauth = await client.post(
        "/api/upload/",
        files={"file": ("legacy.mp3", VALID_MP3_BYTES, "audio/mpeg")},
    )
    assert unauth.status_code == 401

    # Authenticated legacy upload -> preserves exact UploadResponse shape + S3 storage
    up = await client.post(
        "/api/upload/",
        headers={"Authorization": f"Bearer {cand_tok}"},
        files={"file": ("legacy.mp3", VALID_MP3_BYTES, "audio/mpeg")},
    )
    assert up.status_code == 200
    up_body = up.json()
    assert set(up_body.keys()) == {"session_id", "filename", "file_path", "message"}
    assert up_body["file_path"].startswith("s3://iars-test-media/")
    sid = up_body["session_id"]

    dash = await client.get(
        "/api/dashboard/", headers={"Authorization": f"Bearer {cand_tok}"}
    )
    assert dash.status_code == 200
    assert dash.json()["count"] == 1

    detail = await client.get(
        f"/api/dashboard/{sid}",
        headers={"Authorization": f"Bearer {cand_tok}"},
    )
    assert detail.status_code == 200
    assert detail.json()["session_id"] == sid
    assert "report" in detail.json()

    # Candidate cannot delete via legacy endpoint (403); Admin deletes (200) + S3 cleared
    assert (
        await client.delete(
            f"/api/dashboard/{sid}",
            headers={"Authorization": f"Bearer {cand_tok}"},
        )
    ).status_code == 403

    del_ok = await client.delete(
        f"/api/dashboard/{sid}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert del_ok.status_code == 200
    assert len(fake_s3_client.objects) == 0
