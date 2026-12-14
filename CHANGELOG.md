# Changelog

All notable changes to the **Interview Intelligence & Analysis System (IARS)** are documented in this file.

## [Phase 7] — 2026-12-14 — React + TypeScript Frontend *(Conditional Waiver; Preliminary MSW/Mock Verification)*
### Added
- **`P7-T1` Scaffold & Auth Client (`frontend/`)**: Scaffolded Vite + React 18 + TypeScript + Tailwind CSS enterprise SPA with Axios (`withCredentials: true`), strictly in-memory access token storage (`tokenStore`), single-flight `POST /api/v1/auth/refresh` retry lock, normalized `ApiClientError`, TanStack Query, and React Router v7.
- **`P7-T2` Theme, App Shell & Auth Pages**: Built responsive collapsible sidebar + mobile drawer, top bar with profile/role badge, live `/api/v1/health` indicator, light/dark/system theme switcher, accessible modals/tooltips/skeletons/toast notifications, `LoginPage`, `RegisterPage` (Zod 12–128 char password check), and `ProtectedRoute` RBAC guards.
- **`P7-T3` Upload Wizard & Task Polling**: Implemented `DashboardPage` (role-scoped interview history/assigned queue, search/status/role filters, pagination, admin soft-delete modal), `UploadPage` (direct S3 presigned PUT + JSON verification + streaming multipart fallback + interviewer candidate metadata & explicit consent confirmation), and live `TaskProgressPanel` (`GET /api/v1/tasks/{task_id}` polling + retry).
- **`P7-T4` Report Dashboard, Release & Transcripts**: Implemented role-split `InterviewDetailPage` strictly respecting `CandidateInterviewDetailResponse` vs `InterviewDetailResponse`, 8-dimension Recharts Radar & Bar charts, communication metrics, advisory review banner, verbatim evidence & provenance tab, searchable timestamped transcript viewer with admin `access_reason` prompt, JSON/PDF export, `release`/`revoke-release` dialog, media player, and authorized `POST /api/v1/email/send` modal.
- **`P7-T5` Resumes, Admin Console, Containers & Tests**: Implemented `ResumesPage` (standalone ATS match & staff session-transcript alignment), `AdminUsersPage`, `AdminAssignmentsPage` (`POST`/`DELETE /assignments`), `AdminAuditLogsPage`, multi-stage `frontend/Dockerfile` + `nginx.conf`, Vitest + RTL + MSW tests (`src/test/app.test.tsx`), and Playwright E2E spec (`e2e/iars.spec.ts`).

## [Phase 6] — 2026-12-13 — Resume Matching & Asynchronous Email Delivery *(Preliminary Verification Passing / Live Infrastructure Blocked)*
### Added & Changed
- **`P6-T1` Resume Ingestion & ATS Alignment (`backend/app/modules/resumes/`)**:
  - Implemented `POST /api/v1/resumes/upload-and-match` and `POST /api/v1/resumes/match-with-session` (`HTTP 200 OK`) alongside legacy `POST /api/resume/upload-and-match` and `POST /api/resume/match-with-session` with mandatory Bearer JWT and RBAC (`admin` or assigned `interviewer` required for session alignment; `409 TRANSCRIPT_NOT_READY` if transcript is absent).
  - Enforced `.pdf`, `.docx`, `.txt` allowlist, 10 MiB streaming upload limit (`MAX_RESUME_UPLOAD_BYTES`), magic-byte checks, DOCX OOXML ZIP archive integrity/decompressed size guards, bounded thread-offloaded parsing (`pdfplumber`, `python-docx`), private S3 storage (`resumes/{yyyy}/{mm}/{user_id}/{resume_id}{ext}`), PostgreSQL `resumes` persistence, compensating S3 deletion on failure, and `audit_logs` tracking.
  - Upgraded ATS & session matching (`resumes/matcher.py` and legacy `services/resume_matcher.py`) from deprecated `google-generativeai` to `google-genai` (`GEMINI_MODEL=gemini-2.5-flash` configurable) with Pydantic schema validation, `<UNTRUSTED_*>` prompt-injection delimiters, and bounded transient retries.
- **`P6-T2` Asynchronous Email Delivery (`backend/app/modules/notifications/`)**:
  - Implemented `POST /api/v1/email/send` and legacy `POST /api/email/send` (`HTTP 202 Accepted`) queueing `Task(task_type="email_report")` + `OutboxEvent(queue_name="notifications", event_type="iars.tasks.send_notification")` atomically with idempotency keys and active-task conflict checks (`409 EMAIL_ALREADY_IN_PROGRESS`).
  - Enforced dual-stage authorization at both HTTP enqueue and Celery worker runtime (`send_notification_task` / `execute_send_notification_job`): verified active candidate release (`release_status == "released"`, `409 REPORT_NOT_RELEASED` / mid-flight revocation cancellation) and recipient match against recorded `interview.candidate_email` or linked `candidate_id` user email (`403 RECIPIENT_NOT_AUTHORIZED`).
  - Implemented HTML/XML autoescaped Jinja2 rendering (`renderer.py` and refactored `services/email_service.py`) fed exclusively by allowlisted `CandidateReleasedFeedbackSchema` with CRLF header sanitization, plus `SmtpEmailSender` (STARTTLS/SSL/Mailpit) and `SesEmailSender` (`boto3` SES) with strict production guards prohibiting mock delivery, Mailpit container in `docker-compose.yml`, and full Phase 6 unit & preliminary integration tests (`test_p6_resumes_and_notifications.py`, `test_p6_resumes_and_email.py`).

## [Phase 5.1] — 2026-12-13 — Environment Audit, Compose Hardening & RBAC Stabilization
### Added & Changed
- **Workstation Audit (`P5V-T1`)**: Audited Windows environment (`wsl --status` not installed, `docker`/`psql`/`redis-server`/`minio`/`ffmpeg`/`ffprobe` not installed, non-Administrator PowerShell, `GROQ_API_KEY`/`GEMINI_API_KEY` unset); documented PowerShell commands requiring project-owner UAC/license/reboot confirmation.
- **Compose & Alembic Hardening (`P5V-T2` / `P5V-T9`)**: Added dedicated `worker-notifications` service (`-Q notifications`), explicit `-n <service>@%h` worker nodenames + `inspect ping` healthchecks, AI key env passthrough in [docker-compose.yml](docker-compose.yml), and `path_separator = os` in [alembic.ini](backend/alembic.ini) (eliminating 3 Alembic warnings).
- **Candidate Allowlisted Schemas (`Decision 2`)**: Implemented fail-closed, explicitly allowlisted `CandidateInterviewDetailResponse`, `CandidateReleasedFeedbackSchema`, and `CandidateDashboardDetailResponse` on `GET /api/v1/interviews/{session_id}` and `GET /api/dashboard/{session_id}` excluding raw transcripts/quotes, internal notes, rubrics, prompts, and S3 paths.
- **Interviewer Upload Auto-Assignment (`Decision 3`)**: Enforced candidate identity & `candidate_consent=true` validation and atomic transactional `InterviewAssignment` creation + `interview.assignment.auto_created` audit logging for interviewer uploads.
- **Admin/Interviewer Transcript Auditing (`Decision 4`)**: Enforced explicit `access_reason` (`>= 5` chars) or assignment for administrator `/transcript` and `/export` reads and added `interview.transcript.viewed` / `interview.report.exported` audit logs omitting transcript content and credentials.
- **Report Release Migration & APIs (`0003_report_candidate_release.py`)**: Added `release_status` (`pending`/`released`/`revoked`), `released_at`, `released_by`, `candidate_feedback_json`, `revoked_at`, `revoked_by` to `reports`; implemented idempotent & concurrency-safe `POST /api/v1/interviews/{session_id}/release` and `POST /api/v1/interviews/{session_id}/revoke-release`, automatic release reset on report regeneration, and release/revocation audit logging.
- **Verification & Regression Suites (`Decision 5` / `P5V-T10`)**: Added `test_decision5_rbac_visibility.py` and opt-in `test_live_ai_and_media.py` (`media`, `live_ai` markers); verified `whisper_provider` checkpoint matching in `persistence.py`.

## [Phase 5] — 2026-12-12 — AI Pipeline Stabilization & Upgrades
### Added & Fixed
- `P5-T1`: Added S3 streaming download/upload helpers (`s3_client.py`), content-first container magic-byte + `ffprobe` media validator fixing the `duration_seconds: 0.0` defect, 16 kHz mono WAV normalization (`shell=False`, explicit timeouts, temp size/duration limits, guaranteed cleanup), and configurable `WHISPER_MAX_CHUNK_BYTES` (24 MB default) overlapping chunking (`ai_pipeline/media.py`); hardened `utils/video_utils.py`.
- `P5-T2`: Implemented `GroqWhisperTranscriptionService` (`ai_pipeline/transcription.py`) preserving Groq `whisper-large-v3`, `verbose_json` segment timestamps, chunk timestamp offset alignment + overlap word deduplication, non-fabricated empty/silent handling, bounded transient retries, and lazy client initialization in `services/transcription.py`.
- `P5-T3`: Implemented `DeterministicMetricsService` (`ai_pipeline/metrics.py`) distinguishing total recording duration from voiced speaking duration, calculating pauses strictly from timestamped segments (`>= 0.5s`, returning unavailable instead of fabricating punctuation pauses), documenting formulas/units, fixing `services/audio_metrics.py`, and disabling `services/emotion_detector.py` by default without deprecated `google-generativeai` or `mkdtemp` leaks.
- `P5-T4`: Restored `services/analyzer.py` (`analyze_transcript()`), removing obsolete `anthropic` resume-matching code, and implemented `GeminiInterviewScorer` + versioned prompts (`ai_pipeline/scorer.py`, `prompts.py`) using `google-genai` (`gemini-2.5-flash`), Pydantic validation, `<UNTRUSTED_INTERVIEW_TRANSCRIPT>` injection fencing, bounded retries, latency tracking, and advisory human-review disclaimers.
- `P5-T5`: Implemented lease-verified `SqlAlchemyReportPersistenceAdapter`, compatible checkpoint reuse (`media_version`, `whisper_model`, `metrics_algorithm_version`), canonical JSON report assembly + XML-escaped `reportlab` PDF S3 exports (`report_builder.py`, `persistence.py`), `GET /api/v1/interviews/{session_id}/transcript`, `GET /api/v1/interviews/{session_id}/export`, persisted report responses on `GET /api/v1/interviews/{session_id}` & `GET /api/dashboard/{session_id}`, synthetic evaluation harness (`backend/evaluation/`), and Phase 5 unit/integration test suites.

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
