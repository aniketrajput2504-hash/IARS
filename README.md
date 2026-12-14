# Interview Intelligence & Analysis System (IARS)

> **Current Project Status**: **Phase 7 (`P7-T1`–`P7-T5`) — IMPLEMENTATION COMPLETE (CONDITIONAL WAIVER); PRELIMINARY VERIFICATION / LIVE INFRASTRUCTURE VERIFICATION BLOCKED**  
> Backend Phases 0–6 (`P1-T1`–`P6-T2`) pass preliminary SQLite/FakeRedis/FakeS3/mocked-AI/mocked-SMTP tests (`81 passed, 6 skipped`), and the greenfield React + TypeScript + Vite SPA under `frontend/` (`P7-T1`–`P7-T5`) implements all approved API contracts with MSW + Playwright specs. Phase 5.1 & Phase 6 live Docker, PostgreSQL 16, Redis 7, MinIO, Mailpit, FFmpeg, Groq Whisper, Gemini, and live end-to-end frontend-to-backend verification gates remain outstanding before final acceptance.

IARS is an AI-powered Interview Intelligence platform designed to ingest candidate audio/video interviews and resumes, transcribe speech, extract linguistic/prosodic metrics and emotional cues, evaluate candidate responses against role rubrics using LLMs, and deliver structured hiring intelligence reports to recruiters, interviewers, and candidates.

---

## Existing Prototype vs. Target Production Architecture

| Capability | Existing Prototype *(Inspected Read-Only)* | Target Production System *(Proposed)* |
|---|---|---|
| **Backend Framework** | FastAPI v1.0.0 (`backend/main.py`) | Modular Monolith FastAPI (`backend/app/`) with `/api/v1` + legacy `/api/*` compatibility |
| **Frontend** | None (empty `frontend/` directory) | React + TypeScript + Vite SPA behind Nginx |
| **Database** | None (local JSON files in `outputs/` + in-memory `_session_index`) | PostgreSQL 16 + SQLAlchemy 2.x + Alembic (7 core + 4 supporting tables) |
| **Authentication** | None (open unauthenticated endpoints) | JWT access tokens + rotated refresh tokens + Argon2id password hashing |
| **Authorization** | None | RBAC (`admin`, `recruiter`, `interviewer`, `candidate`) + resource assignment checks |
| **Task Execution** | Synchronous HTTP blocking (`POST /api/analyze/`) | Redis + Celery async workers (`media`, `ai`, `notifications`, `maintenance`) + Transactional Outbox |
| **File Storage** | Local disk (`backend/uploads/`, `backend/outputs/`) | AWS S3 with presigned URLs, SSE encryption, lifecycle rules (MinIO for local dev) |
| **AI Pipeline** | Groq Whisper + pydub/regex metrics + Gemini Vision/Text *(note: `analyzer.py` currently broken)* | Stabilized FFmpeg + Whisper `verbose_json` timestamps + real pause/pace metrics + Gemini structured outputs |
| **API Surface** | 8 `/api/*` operations (+ `GET /`) | 23 `/api/v1/*` operations (preserving all 8 existing operations) |
| **Deployment** | Local `uvicorn` (`--reload`, `CORS *`) | Docker, Nginx reverse proxy, AWS (ECS/EC2, RDS, ElastiCache, S3), GitHub Actions CI/CD |

---

## Architecture Overview

```mermaid
flowchart LR
    Client["React SPA (Browser)"] --> Nginx["Nginx Reverse Proxy / TLS"]
    Nginx --> API["FastAPI Modular Monolith"]
    API --> PG["PostgreSQL 16 (Core + Outbox)"]
    API --> Redis["Redis 7 (Broker / Cache / Rate Limit)"]
    API --> S3["AWS S3 (Media, Resumes, Exports)"]
    Outbox["Outbox Relay"] --> Redis
    Redis --> Workers["Celery Workers (FFmpeg, AI, Email)"]
    Workers --> PG
    Workers --> S3
    Workers --> Groq["Groq Whisper API"]
    Workers --> Gemini["Google Gemini API"]
    Workers --> SMTP["SMTP / AWS SES"]
```

---

## Quick Start & Setup Instructions

### 1. Environment Configuration
Copy the example environment file and populate local credentials (never commit `.env`):

```bash
cp backend/.env.example backend/.env
```

Key environment variables (defined in `backend/app/core/config.py`):
- `DATABASE_URL` / `DATABASE_SYNC_URL`: PostgreSQL 16 async (`postgresql+asyncpg://...`) and sync (`postgresql+psycopg://...`) URLs
- `REDIS_URL`: Redis 7 connection URL (`redis://localhost:6379/0`)
- `GEMINI_MODEL`: Default `gemini-2.5-flash` (configurable via env var)
- `CORS_ALLOWED_ORIGINS`: Comma-separated or JSON list of allowed frontend origins (wildcard `*` rejected in `production`)
- `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT_URL`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `S3_USE_PATH_STYLE`: AWS S3 or local MinIO object storage settings
- `MAX_INTERVIEW_UPLOAD_BYTES`, `UPLOAD_CHUNK_SIZE_BYTES`, `S3_PRESIGN_UPLOAD_EXPIRE_SECONDS`, `S3_PRESIGN_DOWNLOAD_EXPIRE_SECONDS`: Upload limits and presigned URL TTLs
- `GEMINI_MODEL`, `GEMINI_PROMPT_VERSION`, `WHISPER_PROVIDER`, `WHISPER_MODEL`, `WHISPER_MAX_CHUNK_BYTES`, `WHISPER_CHUNK_OVERLAP_SECONDS`, `ENABLE_EMOTION_DETECTION`: AI model/chunking/rubric configuration (`gemini-2.5-flash` and `whisper-large-v3` defaults; emotion disabled by default)
- `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `CELERY_WORKER_CONCURRENCY`, `OUTBOX_POLL_INTERVAL_SECONDS`, `TASK_LEASE_TTL_SECONDS`, `WORKER_TEMP_DIR`: Celery 5, Redis broker, outbox relay, and maintenance worker settings
- `MAX_RESUME_UPLOAD_BYTES`, `RESUME_MAX_INPUT_CHARS`, `RESUME_MAX_PAGES`: Resume ingestion validation and extraction caps (10 MiB max, `.pdf`/`.docx`/`.txt`)
- `EMAIL_PROVIDER`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `SMTP_USE_SSL`, `AWS_SES_REGION`, `FROM_EMAIL`, `EMAIL_ALLOW_MOCK_IN_DEV`: Async candidate feedback email delivery (`smtp`, `ses`, and Mailpit on ports `1025`/`8025` in Docker Compose; simulated delivery prohibited in production)

### 2. Local Docker Compose (Recommended)
Starts PostgreSQL 16, Redis 7, MinIO (auto-creating private bucket `iars-dev-media`), Mailpit (SMTP `1025`, UI `http://localhost:8025`), runs `alembic upgrade head`, and launches `backend`, `outbox-relay`, `worker-media`, `worker-ai`, `worker-notifications`, `worker-maintenance`, and `beat`:

```powershell
# Windows prerequisite setup (requires Administrator PowerShell + project-owner approval):
# 1. Install WSL 2 & reboot if needed:
#    wsl --install
# 2. Install Docker Desktop (includes docker compose) and FFmpeg (optional for host CLI):
#    winget install -e --id Docker.DockerDesktop
#    winget install -e --id Gyan.FFmpeg
# 3. Validate and launch containers:
docker compose config
docker compose up --build -d
docker compose ps
docker compose logs --tail=100
```

Verify readiness:
```bash
curl http://localhost:8000/api/v1/health
```

### 3. Local Python Virtual Environment & Testing
```bash
cd backend
python -m venv ../.venv
# Windows PowerShell: ..\.venv\Scripts\Activate.ps1
# Linux/macOS: source ../.venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
```

Run unit, lint, and integration tests:
```bash
cd backend
pytest
ruff check app tests
mypy app
```

> **Note on Preliminary Testing**: When local Docker/PostgreSQL/Redis/MinIO services are unavailable, unit and preliminary tests run against in-memory/temp SQLite, `FakeRedis`, and `FakeBotoS3Client` (`TEST_POSTGRES_URL` and `TEST_MINIO_ENDPOINT` enable live PostgreSQL and MinIO integration tests).

### 3B. React + TypeScript Frontend (`frontend/`)
```bash
cd frontend
cp .env.example .env
npm install
npm run dev          # http://localhost:5173 (proxies /api -> http://localhost:8000)
```
Frontend verification commands:
```bash
cd frontend
npm run lint
npm run typecheck
npm test             # Vitest + React Testing Library + MSW
npm run build
npm run test:e2e     # Playwright E2E (intercepted mock flows by default; live E2E requires running stack)
```

See [CHANGELOG.md](CHANGELOG.md) for phase-by-phase release history.

### 4. Unified Error Handling
All `/api/v1/*` endpoints return a standardized JSON error envelope (`backend/app/core/exceptions.py`) with `error.code`, `error.message`, `error.details`, `error.request_id` (propagated via `X-Request-ID`), and UTC `error.timestamp`.

---

## Documentation Directory

### Core Architecture & Specifications
1. [AGENTS.md](AGENTS.md) — Engineering & AI agent rules, module boundaries, and guardrails
2. [01 — Project Overview](docs/01_PROJECT_OVERVIEW.md) — Baseline inventory, gaps, and target vision
3. [02 — Requirements](docs/02_REQUIREMENTS.md) — Functional & non-functional requirements
4. [03 — System Architecture](docs/03_SYSTEM_ARCHITECTURE.md) — High-level & low-level architecture + ADRs
5. [04 — Database Design](docs/04_DATABASE_DESIGN.md) — 11-table PostgreSQL ERD & schema specification
6. [05 — API Contracts](docs/05_API_CONTRACTS.md) — Preserved 8 endpoints & target 23 API specifications
7. [06 — Authentication](docs/06_AUTHENTICATION.md) — Argon2id, JWT access tokens, refresh token rotation
8. [07 — Authorization](docs/07_AUTHORIZATION.md) — RBAC matrix, ownership & assignment enforcement
9. [08 — AI Pipeline](docs/08_AI_PIPELINE.md) — FFmpeg, Whisper, metrics, emotion detection & Gemini scoring
10. [09 — Task Processing](docs/09_TASK_PROCESSING.md) — Celery queues, transactional outbox, retries & DLQ
11. [10 — Storage Design](docs/10_STORAGE_DESIGN.md) — S3 bucket layout, presigned URLs & cleanup policies
12. [11 — Security](docs/11_SECURITY.md) — Threat model, validation, CORS, secrets & rate limiting
13. [12 — Testing Strategy](docs/12_TESTING_STRATEGY.md) — Test pyramid, mocking, CI gates & load tests
14. [13 — Deployment](docs/13_DEPLOYMENT.md) — Docker, Nginx, AWS topology & CI/CD pipeline
15. [14 — Monitoring](docs/14_MONITORING.md) — Structured logging, metrics, tracing & alerting
16. [15 — Development Roadmap](docs/15_DEVELOPMENT_ROADMAP.md) — Phase-by-phase tasks, tests & acceptance criteria
17. [16 — Progress Tracker](docs/16_PROGRESS_TRACKER.md) — Live phase & deliverable status

### Architecture Decision Records (ADRs)
- [ADR-001: Modular Monolith over Microservices](docs/adr/ADR-001-modular-monolith.md)
- [ADR-002: PostgreSQL as Primary Relational & JSONB Store](docs/adr/ADR-002-postgresql.md)
- [ADR-003: JWT Access Tokens + Rotated Refresh Tokens](docs/adr/ADR-003-jwt-authentication.md)
- [ADR-004: Celery + Redis + Transactional Outbox for Async Processing](docs/adr/ADR-004-celery-task-queue.md)
