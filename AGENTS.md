# AGENTS.md — Engineering & AI Agent Guidelines

> **Scope**: Governing instructions for human engineers and autonomous coding agents working on the **Interview Intelligence & Analysis System (IARS)**.  
> **Current Phase**: Phase 7 (`P7-T1`–`P7-T5`) — **IMPLEMENTATION COMPLETE — PRELIMINARY VERIFICATION PASSED / LIVE FULL-STACK VERIFICATION BLOCKED** *(Phase 5.1 & Phase 6 live WSL 2 / Docker / PostgreSQL 16 / Redis 7 / MinIO / Mailpit / FFmpeg / AI provider verification gates remain mandatory before final acceptance and production readiness).*

---

## 1. Repository State & Source of Truth

| Artifact / Location | Status | Notes |
|---|---|---|
| `c:\Coding\project` (this repository) | **Active Workspace (Phase 0)** | Contains Phase 0 architecture documentation, ADRs, roadmap, and progress tracker. Application source code has not yet been imported or scaffolded here. |
| `C:\Coding\hackathon\new\pseudo-iras\interview-intelligence` | **Existing Prototype (Read-Only Reference)** | Working FastAPI v1.0.0 prototype inspected in read-only mode. Contains 5 route modules (8 `/api/*` operations + `GET /`), 7 service modules, 3 utility modules, Pydantic schemas, local `uploads/` & `outputs/` JSON storage. |
| `C:\Coding\hackathon\IRAs\interview-intelligence` | **Empty Scaffold (0-byte files)** | Non-functional empty directory tree from an earlier prototype attempt. Do not treat as implemented code. |
| `C:\Coding\hackathon\frontend` | **Empty Directory** | No React frontend exists yet; the React UI is entirely greenfield (Target Phase 7). |

### Critical Ground-Truth Rule
- **Never claim a proposed component is already implemented** unless verified directly in source files.
- Always distinguish **Existing (Prototype)** vs. **Target (Proposed)** in documentation, PRs, and progress updates.

---

## 2. Target Architecture Summary

- **Architecture Style**: Modular Monolith (single deployable backend codebase with strict bounded-context module boundaries + separate Celery worker processes sharing the domain core).
- **Backend**: Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x (async + sync worker sessions), Alembic.
- **Frontend**: React (TypeScript, Vite) served via Nginx / CDN.
- **Database**: PostgreSQL 16 (7 core tables + 4 supporting tables, UUID PKs, JSONB metrics/reports, transactional outbox).
- **Cache & Broker**: Redis 7 (Celery broker/backend, rate limiting, JWT JTI denylist/cache).
- **Task Processing**: Celery 5 workers with dedicated queues (`media`, `ai`, `notifications`, `maintenance`) + transactional outbox relay.
- **Storage**: AWS S3 (presigned PUT/GET, SSE-S3/KMS, lifecycle policies, local MinIO/LocalStack for dev).
- **AI & Media**: FFmpeg / ffprobe, Groq Whisper (`whisper-large-v3`), Google Gemini (`google-genai` SDK, default `gemini-2.5-flash`, env-configurable), `pdfplumber`, `python-docx`.
- **Security**: JWT (RS256/EdDSA or HS256 short-lived access + rotated opaque refresh tokens), Argon2id password hashing, RBAC (`admin`, `recruiter`, `interviewer`, `candidate`), audit logging.
- **Deployment**: Docker, Docker Compose (local), Nginx reverse proxy, AWS (**EC2** for initial deployment in Docker-compatible topology for future migration to **ECS Fargate**, RDS PostgreSQL, ElastiCache Redis, S3, CloudWatch), GitHub Actions CI/CD.

---

## 3. Target Modular Monolith Layout

When Phase 1 begins, the backend will be structured by domain module under `backend/app/`:

```text
backend/app/
├── main.py                     # FastAPI app factory, lifespan, middleware, router registration
├── core/                       # Config, logging, exceptions, security primitives, DB/Redis clients
├── modules/
│   ├── auth/                   # Registration, login, JWT issue/refresh/logout, Argon2id
│   ├── users/                  # User profiles, admin user management, RBAC role assignments
│   ├── interviews/             # Upload orchestration, interview lifecycle, assignments, legacy /api/* adapters
│   ├── ai_pipeline/            # Transcription, audio metrics, emotion detection, Gemini scoring, report builder
│   ├── resumes/                # Resume upload, parsing, ATS & transcript alignment
│   ├── notifications/          # Email rendering (Jinja2) & SMTP/SES delivery
│   ├── tasks/                  # Celery app, task definitions, outbox publisher, retry/DLQ handlers
│   └── audit/                  # Immutable audit log writer & admin query API
├── shared/                     # Storage (S3 client), FFmpeg wrapper, pagination, base ORM mixins
└── migrations/                 # Alembic versioned schema migrations
```

### Module Boundary Rules
1. **No cross-module ORM table imports** for writes: modules communicate via explicit service interfaces or domain/outbox events.
2. **Routers are thin**: validate Pydantic input, enforce AuthN/AuthZ dependencies, delegate to service layer, return typed response schemas.
3. **Never block FastAPI event loop**: CPU-bound (FFmpeg, `pdfplumber`) and long network/AI calls run in Celery workers, not inside HTTP request handlers.
4. **Preserve Legacy Contracts**: The existing 8 `/api/*` operations must remain callable via compatibility adapters or documented versioned mappings until clients migrate.

---

## 4. Coding & Security Guardrails for Agents

1. **No Secrets in Git**: Never commit `.env`, API keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, SMTP credentials), or sample PII (`backend/uploads/`, `backend/sample_data/`).
2. **Database Migrations**: Every schema change requires an Alembic migration with reversible `upgrade()` and `downgrade()`. Never edit applied migrations.
3. **Password Hashing**: Use `argon2-cffi` (`argon2id`) only; never MD5, SHA256, or plain bcrypt for passwords.
4. **Input Validation**: Enforce file extension allowlists, MIME/magic-byte verification, and byte-size limits via streaming or S3 presigned policy conditions (never `await file.read()` unbounded into RAM).
5. **Testing Gate**: Every new module/endpoint must ship with unit tests and integration tests (`pytest` + `httpx.AsyncClient`) mocking external AI/SMTP/S3 APIs in CI.
6. **Phase Gate Discipline**: Check `docs/16_PROGRESS_TRACKER.md` and `docs/15_DEVELOPMENT_ROADMAP.md` before starting any task. Do not implement future-phase scope out of order without updating the tracker.

---

## 5. Key Documentation Index

- [README.md](README.md) — Quick overview and repository map
- [docs/01_PROJECT_OVERVIEW.md](docs/01_PROJECT_OVERVIEW.md) — Current vs. target state & business goals
- [docs/02_REQUIREMENTS.md](docs/02_REQUIREMENTS.md) — Functional & non-functional requirements
- [docs/03_SYSTEM_ARCHITECTURE.md](docs/03_SYSTEM_ARCHITECTURE.md) — High-level & low-level architecture + ADR links
- [docs/04_DATABASE_DESIGN.md](docs/04_DATABASE_DESIGN.md) — 11-table PostgreSQL ERD & schema specification
- [docs/05_API_CONTRACTS.md](docs/05_API_CONTRACTS.md) — Existing 8 operations & target 23 API contracts
- [docs/06_AUTHENTICATION.md](docs/06_AUTHENTICATION.md) — JWT & Argon2id authentication design
- [docs/07_AUTHORIZATION.md](docs/07_AUTHORIZATION.md) — RBAC permission matrix & resource ownership
- [docs/08_AI_PIPELINE.md](docs/08_AI_PIPELINE.md) — FFmpeg, Whisper, audio metrics, emotion & Gemini pipeline
- [docs/09_TASK_PROCESSING.md](docs/09_TASK_PROCESSING.md) — Celery queues, transactional outbox & retries
- [docs/10_STORAGE_DESIGN.md](docs/10_STORAGE_DESIGN.md) — S3 object layout, presigned uploads & lifecycle
- [docs/11_SECURITY.md](docs/11_SECURITY.md) — Threat model & OWASP ASVS controls
- [docs/12_TESTING_STRATEGY.md](docs/12_TESTING_STRATEGY.md) — Unit, integration, contract, E2E & load testing
- [docs/13_DEPLOYMENT.md](docs/13_DEPLOYMENT.md) — Docker, Nginx, AWS infrastructure & CI/CD
- [docs/14_MONITORING.md](docs/14_MONITORING.md) — Structured logs, Prometheus/CloudWatch metrics & alerts
- [docs/15_DEVELOPMENT_ROADMAP.md](docs/15_DEVELOPMENT_ROADMAP.md) — Phased implementation plan & acceptance criteria
- [docs/16_PROGRESS_TRACKER.md](docs/16_PROGRESS_TRACKER.md) — Live phase & task status tracker
