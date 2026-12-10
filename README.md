# Interview Intelligence & Analysis System (IARS)

> **Current Project Status**: **Phase 0 Complete (Documentation & Architecture)**  
> Application source code has **not** been modified or deployed yet. Phase 1 begins upon architecture approval.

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
