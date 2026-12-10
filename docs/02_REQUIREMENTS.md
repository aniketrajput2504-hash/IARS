# 02 — System Requirements

> **Status Distinction**: Items marked **[Existing - Prototype]** reflect capabilities observed in `C:\Coding\hackathon\new\pseudo-iras\interview-intelligence`. Items marked **[Target - Proposed]** define production upgrades to be implemented in Phases 1–9.

---

## 1. Functional Requirements

### 1.1 Identity, Authentication & Access Control
| ID | Requirement | Status |
|---|---|---|
| **FR-01** | Users can register (`candidate`, `interviewer`, `recruiter` via invitation/controlled flow) with email and strong password hashed via **Argon2id**. | **[Target]** |
| **FR-02** | Users authenticate via `POST /api/v1/auth/login` receiving a short-lived JWT access token (15 min) and a rotated opaque refresh token (7 days). | **[Target]** |
| **FR-03** | Refresh token rotation detects token replay/theft and revokes the entire token family immediately. | **[Target]** |
| **FR-04** | Role-Based Access Control enforces permissions for `admin`, `recruiter`, `interviewer`, and `candidate`, combined with `interview_assignments` ownership scoping. | **[Target]** |
| **FR-05** | All sensitive security and data-lifecycle actions (login, role change, report access, export, deletion, email send) record immutable entries in `audit_logs`. | **[Target]** |

### 1.2 Media Ingestion & Storage
| ID | Requirement | Status |
|---|---|---|
| **FR-06** | System accepts audio (`.mp3`, `.wav`, `.m4a`, `.ogg`, `.flac`) and video (`.mp4`, `.webm`, `.mov`, `.avi`) interview recordings. | **[Existing]** *(extended with `.flac` consistency & magic-byte checks)* |
| **FR-07** | Legacy direct multipart upload (`POST /api/upload/`) remains functional and streams uploads safely to S3 without unbounded memory buffering. | **[Existing -> Upgraded]** |
| **FR-08** | Production React UI uploads large media directly to AWS S3 via time-limited presigned PUT URLs (`POST /api/v1/interviews/presign`) with content-type and size conditions. | **[Target]** |
| **FR-09** | Deleting an interview (`DELETE /api/v1/interviews/{session_id}` or legacy `DELETE /api/dashboard/{session_id}`) soft-deletes DB records and schedules asynchronous S3 object purge (media, extracted audio, frames, exports). | **[Existing -> Upgraded]** |

### 1.3 Asynchronous AI & Media Processing
| ID | Requirement | Status |
|---|---|---|
| **FR-10** | Triggering analysis (`POST /api/v1/interviews/{session_id}/analyze` or legacy `POST /api/analyze/`) enqueues a Celery workflow via Transactional Outbox and returns `202 Accepted` with a `task_id`. | **[Target]** *(replaces synchronous blocking)* |
| **FR-11** | Video recordings have 16kHz mono PCM WAV audio extracted and keyframes sampled via FFmpeg, with deterministic temporary file cleanup in `finally` blocks. | **[Existing -> Hardened]** |
| **FR-12** | Speech transcription uses Groq Whisper (`whisper-large-v3`) with `verbose_json` segment timestamps; files exceeding Whisper's 25 MB limit are chunked via FFmpeg rather than failing outright. | **[Existing -> Upgraded]** |
| **FR-13** | Linguistic & audio metrics compute duration (via `ffprobe` primary + `pydub` fallback), WPM pace, filler-word breakdown, TTR vocabulary diversity, and real inter-segment pause metrics from Whisper timestamps. | **[Existing -> Fixed & Upgraded]** |
| **FR-14** | Emotion analysis evaluates sampled video frames via Gemini Vision and vocal prosody features (replacing hardcoded audio stub or clearly marking confidence/availability). | **[Existing -> Upgraded]** |
| **FR-15** | Transcript evaluation uses Google Gemini (`analyze_transcript` restored and upgraded) with schema-validated JSON output covering 8 competency dimensions (1–10), overall score (0–100), strengths, weaknesses, tips, summary, and hire recommendation. | **[Existing Defect -> Restored & Upgraded]** |
| **FR-16** | Clients can poll task stage progress (`GET /api/v1/tasks/{task_id}`) and retry dead-lettered/failed tasks idempotently (`POST /api/v1/tasks/{task_id}/retry`). | **[Target]** |

### 1.4 Reporting, Resume Matching & Notifications
| ID | Requirement | Status |
|---|---|---|
| **FR-17** | Dashboard endpoints list RBAC-scoped interviews with pagination, search, status, and score filters (`GET /api/v1/interviews`, preserving `GET /api/dashboard/`). | **[Existing -> Upgraded]** |
| **FR-18** | Authorized users can view formatted reports, raw timestamped transcripts (`GET /api/v1/interviews/{session_id}/transcript`), and export reports in JSON/PDF (`GET /api/v1/interviews/{session_id}/export`). | **[Existing -> Expanded]** |
| **FR-19** | Resume matching supports PDF/DOCX/TXT extraction and ATS evaluation against a job role/JD alone or combined with an interview transcript (`POST /api/v1/resumes/upload-and-match`, `match-with-session`), persisting results in `resumes`. | **[Existing -> Upgraded]** |
| **FR-20** | Report email delivery (`POST /api/v1/email/send`) runs asynchronously via Celery (`notifications` queue) using Jinja2 templates and AWS SES / SMTP with retry handling. | **[Existing -> Upgraded]** |

---

## 2. Non-Functional Requirements

| ID | Category | Target Specification |
|---|---|---|
| **NFR-01** | **API Latency** | Control-plane API endpoints (auth, list, get report, task status, enqueue) respond in **p95 < 250 ms**; upload presign < 150 ms. |
| **NFR-02** | **Processing Throughput** | End-to-end AI analysis for a 15-minute interview completes within **< 90 seconds** p95 under normal worker load, with zero HTTP worker blocking. |
| **NFR-03** | **Availability** | API tier targets **99.9% uptime** across multi-AZ AWS deployment behind ALB + Nginx with graceful shutdown and zero-downtime rolling deploys. |
| **NFR-04** | **Scalability** | Stateless FastAPI replicas scale horizontally (HPA/ECS Auto Scaling); Celery `media` and `ai` workers scale independently on queue depth. |
| **NFR-05** | **Durability & Consistency** | PostgreSQL RDS Multi-AZ with automated daily snapshots (7–30 day retention) and S3 versioning/encryption (`99.999999999%` object durability). Zero lost jobs via Transactional Outbox. |
| **NFR-06** | **Security** | TLS 1.2+ in transit, AES-256/KMS at rest, Argon2id (`time_cost>=3, memory_cost>=65536`), strict allowlisted CORS, per-IP/per-user Redis rate limiting, zero secrets in repo. |
| **NFR-07** | **Compatibility** | Existing 8 `/api/*` paths remain backward-compatible during migration window via thin adapter layer mapped to v1 services. |
| **NFR-08** | **Observability** | 100% of API requests and Celery tasks emit structured JSON logs with `correlation_id`, `user_id`, `interview_id`, `task_id`; Prometheus/CloudWatch metrics exported. |
| **NFR-09** | **Testability & CI** | Automated CI enforces linting, static type checking (`mypy`/`ruff`), >= 80% backend unit/integration coverage (with mocked external AI/S3/SMTP), and frontend build checks on every PR. |
| **NFR-10** | **Maintainability** | Modular monolith boundaries isolate domain modules; all DB schema changes are versioned in Alembic with tested `upgrade` and `downgrade` scripts. |
