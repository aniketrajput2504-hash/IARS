# 15 — Development Roadmap

> **Governing Rule**: Each phase requires passing its Testing Requirements and Acceptance Criteria before advancing. **Phase 0 is complete; Phase 1 begins only after explicit user approval.**

---

## Phase 0 — Documentation & Architecture *(Completed)*
- **Task IDs**: `P0-T1` (Read-only baseline inspection), `P0-T2` (`AGENTS.md` & `README.md`), `P0-T3` (ADRs 001–004), `P0-T4` (`docs/01`–`14` architecture specs & 10 Mermaid diagrams), `P0-T5` (Roadmap & Progress Tracker), `P0-T6` (Push Phase 0 docs to `IARS.git`).
- **Prerequisites**: Access to existing prototype (`C:\Coding\hackathon\new\pseudo-iras\interview-intelligence`) and target repository.
- **Implementation Scope**: Pure architecture & documentation; zero application source code edits.
- **Deliverables**: 18 requested documents + 4 ADR files.
- **Testing Requirements**: Manual review of all 10 Mermaid diagrams, 11 database tables, 8 legacy + 23 target API contracts, and factual alignment with inspected prototype.
- **Acceptance Criteria**: All 18 documents + 4 ADRs committed and pushed; blockers and approval items reported.

---

## Phase 1 — Repository Bootstrap, Core Config & PostgreSQL Schema
- **Task IDs**:
  - `P1-T1`: Import/preserve baseline prototype reference into modular `backend/app/` skeleton (without committing `.env`, `uploads/`, `dummy.mp3`, or `scratch_debug.py`).
  - `P1-T2`: Implement `app/core/config.py`, `logging.py`, `exceptions.py`, `database.py` (SQLAlchemy 2.x async/sync), and `redis.py`.
  - `P1-T3`: Implement SQLAlchemy models for all **7 core tables** (`users`, `interviews`, `transcripts`, `metrics`, `reports`, `resumes`, `tasks`) + **4 supporting tables** (`refresh_tokens`, `interview_assignments`, `audit_logs`, `outbox_events`).
  - `P1-T4`: Initialize Alembic and generate initial schema migration (`0001_initial_schema.py`), plus `GET /api/v1/health` (Op #1) and preserved `GET /`.
  - `P1-T5`: Create local `docker-compose.yml` (`postgres`, `redis`, `minio`, `mailpit`, `api`).
- **Prerequisites**: Phase 0 approval + user decision on importing baseline source files.
- **Implementation Scope**: Core modular monolith layout, DB engine, Alembic, health endpoints, local Docker services.
- **Deliverables**: `backend/app/core/*`, ORM models, Alembic migration, `docker-compose.yml`, Op #1 `GET /api/v1/health`.
- **Testing Requirements**: `alembic upgrade head && alembic downgrade base && alembic upgrade head` passes cleanly against Postgres; `pytest` integration tests verify table constraints and `GET /api/v1/health` returns `200` (and `503` when DB/Redis mocked down).
- **Acceptance Criteria**: Clean local container startup, all 11 tables migrated reversibly, health endpoint reports live Postgres/Redis status.

---

## Phase 2 — Authentication, RBAC & Audit Logging
- **Task IDs**:
  - `P2-T1`: Implement Argon2id password hashing, JWT `RS256/HS256` issue/verify, and opaque refresh token hashing in `app/core/security.py`.
  - `P2-T2`: Implement `auth` module (Ops #2–#6: `register`, `login`, `refresh` with reuse detection, `logout`, `me`).
  - `P2-T3`: Implement `users` module (Ops #7–#8: list users, update role/active status) + Redis JTI/user revocation denylist.
  - `P2-T4`: Implement `audit` module (Op #23: `GET /api/v1/audit-logs` + `AuditService` writer).
  - `P2-T5`: Implement `require_roles` and `InterviewAccessChecker` RBAC dependencies (`interview_assignments`).
- **Prerequisites**: Phase 1 complete (`users`, `refresh_tokens`, `interview_assignments`, `audit_logs` tables live).
- **Implementation Scope**: Complete AuthN/AuthZ and audit trail foundation.
- **Deliverables**: `modules/auth`, `modules/users`, `modules/audit`, Redis rate limiter on `/auth/login` & `/auth/register`.
- **Testing Requirements**: Unit tests for Argon2id, JWT claims, timing-safe login; integration tests for refresh rotation, token-reuse family revocation, admin role enforcement, and `401`/`403` responses.
- **Acceptance Criteria**: All auth endpoints pass contract tests; refresh token replay revokes the entire token family and writes an `audit_logs` entry.

---

## Phase 3 — AWS S3 Storage & Interview Ingestion *(Implemented — Preliminary Tests)*
- **Task IDs**:
  - `P3-T1`: Implement `shared/storage/s3_client.py` (presigned PUT/GET, streaming multipart upload, `HeadObject`, `read_object_range`, delete) supporting AWS S3 and local MinIO.
  - `P3-T2`: Implement Op #9 (`POST /api/v1/interviews/presign`) and Op #10 (`POST /api/v1/interviews/upload` JSON confirmation + streaming multipart) with magic-byte and path-traversal validation.
  - `P3-T3`: Implement Ops #12–#14, #17, and `GET /{session_id}/media` (`GET /api/v1/interviews` pagination/filtering, detail, authorized media URL, soft-delete + synchronous S3 cleanup, assignments).
  - `P3-T4`: Wire legacy `/api/upload/` and `/api/dashboard/*` compatibility adapters to S3 + PostgreSQL with mandatory Bearer JWT.
- **Prerequisites**: Phase 2 complete.
- **Implementation Scope**: Replace local disk `uploads/` and `_session_index` with S3 + PostgreSQL `interviews`.
- **Deliverables**: `shared/storage/s3_client.py`, `modules/interviews/*` CRUD & legacy adapters.
- **Testing Requirements**: Integration tests against MinIO verifying presign URL generation, streaming upload without memory buffering, RBAC scoping (`owner` vs `assigned interviewer` vs `candidate`), and soft delete.
- **Acceptance Criteria**: Zero files written to local `backend/uploads/`; preserved legacy `/api/upload/` and `/api/dashboard/*` contracts pass regression tests.

---

## Phase 4 — Asynchronous Celery Workers & Transactional Outbox
- **Task IDs**:
  - `P4-T1`: Configure Celery 5 app (`modules/tasks/celery_app.py`) with queues `media`, `ai`, `notifications`, `maintenance`, `dlq`.
  - `P4-T2`: Implement Transactional Outbox relay (immediate post-commit trigger + Beat 2s fallback sweep using `FOR UPDATE SKIP LOCKED`).
  - `P4-T3`: Implement Ops #11, #18, #19 (`POST /analyze` -> `202`, `GET /tasks/{task_id}`, `POST /tasks/{task_id}/retry`).
  - `P4-T4`: Implement `maintenance` tasks (`s3_purge`, stale `pending_upload` cleanup, stuck task reaper).
- **Prerequisites**: Phase 3 complete.
- **Implementation Scope**: Non-blocking job orchestration, task state tracking, idempotency, retries, and DLQ.
- **Deliverables**: `modules/tasks/*`, Celery worker & beat Docker services, legacy `POST /api/analyze/` adapter.
- **Testing Requirements**: Integration tests verifying atomic DB + outbox commits, duplicate `/analyze` `409` guard, retry backoff, DLQ transition after `max_attempts`, and manual `/retry`.
- **Acceptance Criteria**: Triggering analysis returns `202 Accepted` in < 150ms; worker failure/restart does not lose queued jobs.

---

## Phase 5 — AI Pipeline Stabilization & Upgrades
- **Task IDs**:
  - `P5-T1`: Implement hardened `shared/media/ffmpeg_wrapper.py` (`ffprobe` duration, 16kHz WAV extraction, audio chunking > 24 MB, keyframe extraction, `TemporaryDirectory` cleanup).
  - `P5-T2`: Upgrade `ai_pipeline/transcription.py` to Groq Whisper `verbose_json` segment timestamps + chunk offset stitching.
  - `P5-T3`: Fix & upgrade `ai_pipeline/audio_metrics.py` (authoritative `ffprobe`/Whisper duration fixing `0.0` bug, real inter-segment pause computation, filler breakdown, TTR).
  - `P5-T4`: **Restore & upgrade `ai_pipeline/scorer.py`** (fixes broken `analyzer.py` defect) using `google-genai` structured JSON output, prompt-injection delimiters, and 8-dimension rubric validation.
  - `P5-T5`: Upgrade `ai_pipeline/emotion.py` (async/batched Gemini Vision keyframes + deterministic acoustic baseline replacing silent stub) & `report.py` (Ops #15–#16: `/transcript` & `/export` JSON/PDF).
- **Prerequisites**: Phase 4 complete.
- **Implementation Scope**: End-to-end `worker-media` + `worker-ai` execution pipeline persisting `transcripts`, `metrics`, and `reports`.
- **Deliverables**: `modules/ai_pipeline/*`, Ops #15–#16, optional legacy JSON backfill CLI.
- **Testing Requirements**: Unit tests with mocked Groq/Gemini + real `ffmpeg` test on 1s fixture; regression test verifying non-zero `duration_seconds`/`speech_pace_wpm` and valid 8-dimension `AIScores`.
- **Acceptance Criteria**: Full audio & video analysis pipelines complete asynchronously in Celery, persist normalized DB rows, and leave zero leaked temp files.

---

## Phase 6 — Resume Matching & Async Email Delivery
- **Task IDs**:
  - `P6-T1`: Upgrade `modules/resumes` (Ops #21–#22 + legacy `/api/resume/*` aliases): validate extensions & magic bytes on both routes, store resumes in S3, migrate matcher to `google-genai` structured output, persist `resumes` table.
  - `P6-T2`: Upgrade `modules/notifications` (Op #20 + legacy `/api/email/send`): enqueue Jinja2 HTML email via outbox -> `notifications` Celery worker using AWS SES / SMTP with retry handling and fail-fast prod config.
- **Prerequisites**: Phase 5 complete.
- **Implementation Scope**: Complete remaining preserved API operations (#6, #7, #8) in production architecture.
- **Deliverables**: `modules/resumes/*`, `modules/notifications/*`, all **23 target operations** + **8 legacy operations** operational.
- **Testing Requirements**: Integration tests with Mailpit SMTP sink, PDF/DOCX/TXT extraction fixtures, and mocked Gemini ATS responses.
- **Acceptance Criteria**: All 23 `/api/v1/*` and 8 legacy `/api/*` operations pass contract test suite with >= 80% total backend coverage.

---

## Phase 7 — React Frontend Application
- **Task IDs**:
  - `P7-T1`: Scaffold React + TypeScript + Vite app under `frontend/` with API client (in-memory JWT + automatic `/auth/refresh` interceptor).
  - `P7-T2`: Build Auth pages (Login, Register) and RBAC-aware navigation shell.
  - `P7-T3`: Build Interview Upload wizard (direct S3 presigned upload with progress bar) + Live Task Status polling view.
  - `P7-T4`: Build Report Dashboard (8-dimension radar/bar charts, audio pace/filler metrics, emotion timeline, timestamped searchable transcript, JSON/PDF export, email modal).
  - `P7-T5`: Build Resume Matcher UI and Admin Panel (users/roles, interview assignments, audit logs).
- **Prerequisites**: Phase 6 complete (backend API contracts frozen).
- **Implementation Scope**: Greenfield React UI (replacing empty `C:\Coding\hackathon\frontend`).
- **Deliverables**: `frontend/` TypeScript SPA + Vitest component tests + Playwright E2E suite.
- **Testing Requirements**: `npm run lint`, `tsc --noEmit`, Vitest unit tests, Playwright E2E happy paths against Docker Compose stack.
- **Acceptance Criteria**: Users can complete full login -> upload -> analysis -> report -> resume -> email workflow via UI without errors.

---

## Phase 8 — Security Hardening, Observability & Load Testing
- **Task IDs**:
  - `P8-T1`: Configure `prometheus-fastapi-instrumentator`, Celery task metrics, Flower dashboard, and `import-linter` modular boundary checks.
  - `P8-T2`: Enforce Nginx security headers, strict CORS allowlists, Redis rate limiting across all routes, and OWASP ZAP / Trivy / `pip-audit` remediation.
  - `P8-T3`: Execute Locust / k6 load tests against multi-worker Docker stack and tune SQLAlchemy/Redis/Celery pool settings.
- **Prerequisites**: Phase 7 complete.
- **Implementation Scope**: Production hardening, SLO verification, and observability wiring.
- **Deliverables**: Prometheus/Grafana configs, Nginx production config, load test report.
- **Testing Requirements**: Load test confirms API p95 < 250ms; 0 critical/high vulnerabilities in Trivy/audit; `import-linter` passes.
- **Acceptance Criteria**: All NFRs (`NFR-01` through `NFR-10`) verified and signed off.

---

## Phase 9 — AWS Production Infrastructure & CI/CD Rollout
- **Task IDs**:
  - `P9-T1`: Author GitHub Actions CI/CD workflows (`.github/workflows/ci.yml`, `deploy.yml`).
  - `P9-T2`: Provision AWS infrastructure (Terraform/IaC for VPC, RDS Multi-AZ, ElastiCache, S3, Secrets Manager, ECS Fargate, ALB, CloudFront, CloudWatch alarms).
  - `P9-T3`: Deploy to Staging, execute smoke + Playwright E2E suite, then perform gated Production rollout.
- **Prerequisites**: Phase 8 complete + AWS credentials/account approval.
- **Implementation Scope**: Infrastructure-as-Code, automated pipelines, and production launch.
- **Deliverables**: `.github/workflows/*`, `infra/` IaC definitions, live staging & production environments.
- **Testing Requirements**: Staging E2E pass, Alembic pre-deploy migration verification, post-deploy `/api/v1/health` smoke test, CloudWatch alarm test.
- **Acceptance Criteria**: Production deployment live with TLS, automated backups, monitoring alerts active, and zero downtime.
