# Changelog

All notable changes to the **Interview Intelligence & Analysis System (IARS)** are documented in this file.

## [Phase 4] — 2026-12-11 — Asynchronous Celery Workers & Transactional Outbox
### Added
- `P4-T1`: Celery 5 application (`backend/app/modules/tasks/celery_app.py`) with Redis broker/backend, explicit routing across `media`, `ai`, `notifications`, `maintenance`, and `dlq` queues, JSON serialization, `acks_late=True`, `reject_on_worker_lost=True`, time limits, Beat schedule, and exponential backoff with jitter.
- `P4-T2`: Alembic migration `0002_phase4_tasks_leases.py` adding `tasks.worker_id`, `heartbeat_at`, `lease_expires_at`, `'retrying'` status, partial unique index `uq_tasks_active_interview_type`, and `outbox_events` lease claims (`claimed_by`, `claimed_at`, `claim_expires_at`).
- `P4-T2`: Independent `OutboxRelayService` (`backend/app/modules/tasks/outbox_relay.py`) polling PostgreSQL with `FOR UPDATE SKIP LOCKED` + lease claims, deterministic `celery_task_id` publication, sanitized errors, exponential retry backoff, and abandoned-claim recovery.
- `P4-T3`: Task lifecycle state machine (`state_machine.py`), `POST /api/v1/interviews/{session_id}/analyze` (`202 Accepted`), `GET /api/v1/tasks/{task_id}`, `POST /api/v1/tasks/{task_id}/retry` (`202 Accepted`), and legacy `POST /api/analyze/` integration.
- `P4-T4`: Worker execution (`definitions.py`), idempotent `s3_purge`, stuck-task reaper, outbox recovery, safe temp directory cleanup, stale pending upload cleanup (`maintenance.py`), Phase 5 AI pipeline boundary ports (`ai_pipeline/interfaces.py`), and `outbox-relay` / Celery worker / `beat` services in `docker-compose.yml`.
- Preliminary unit/integration tests (`test_celery_and_state_machine.py`, `test_tasks_and_outbox.py`) and `@pytest.mark.celery_live` smoke test (`test_live_celery.py`).

## [Phase 3] — 2026-12-11 — AWS S3 / MinIO Storage & Interview Ingestion
### Added
- `P3-T1`: `S3StorageService` (`backend/app/shared/storage/s3_client.py`) using `boto3` with AWS S3 & MinIO path-style support, bounded-memory streaming multipart upload, SHA-256 checksums, presigned PUT/GET URLs, `head_object`, byte-range reads, and centralized `StorageError` / `StorageObjectNotFoundError` exceptions.
- `P3-T1`: MinIO and `minio-init` services added to `docker-compose.yml` alongside updated S3 configuration variables in `backend/app/core/config.py` and `backend/.env.example`.
- `P3-T2`: Media security validation (`backend/app/modules/interviews/validation.py`) enforcing path-traversal blocking, extension allowlists, MIME type matching, file size caps, and container magic-byte inspection.
- `P3-T2`: `POST /api/v1/interviews/presign` and dual-mode `POST /api/v1/interviews/upload` (presigned JSON completion verification + backend-mediated streaming multipart upload) with compensating S3/DB cleanup.
- `P3-T3`: Pagination and filtering (`status`, `job_role`, `search`, `page`, `page_size`) on `GET /api/v1/interviews`, `InterviewDetailResponse` on `GET /api/v1/interviews/{session_id}`, authorized presigned download endpoint `GET /api/v1/interviews/{session_id}/media`, and S3 object deletion on soft delete.
- `P3-T4`: Wired legacy `POST /api/upload/`, `GET /api/dashboard/`, `GET /api/dashboard/{session_id}`, and `DELETE /api/dashboard/{session_id}` through S3 + PostgreSQL with mandatory Bearer JWT.
- Preliminary unit/integration test suites (`test_storage_and_validation.py`, `test_interviews_storage.py`) and `@pytest.mark.minio` live smoke test (`test_live_minio.py`).

## [Phase 2] — 2026-12-11 — Authentication, RBAC & Audit Logging
### Added
- `P2-T1`–`P2-T5`: Argon2id hashing, `HS256` JWT (15-min TTL, `iss`/`aud`/`type`/`jti` validation), rotated opaque refresh tokens (7-day TTL) with reuse-detection family revocation, Redis rate limiting & JTI denylist, admin user management, RBAC (`candidate`, `interviewer`, `admin`), `interview_assignments`, immutable `audit_logs`, and mandatory JWT across all 8 legacy `/api/*` routes.

## [Phase 1] — 2026-12-11 — Core Infrastructure & PostgreSQL Schema
### Added
- `P1-T1`–`P1-T5`: Clean baseline prototype import, modular `backend/app/` layout, 11 SQLAlchemy 2.x ORM models, initial Alembic migration `0001_initial_schema.py`, `/api/v1/health`, `Dockerfile`, and `docker-compose.yml`.

## [Phase 0] — 2026-12-11 — Architecture & Documentation
### Added
- `AGENTS.md`, `README.md`, `docs/01`–`docs/16`, and `docs/adr/ADR-001`–`ADR-004` with 10 Mermaid diagrams.
