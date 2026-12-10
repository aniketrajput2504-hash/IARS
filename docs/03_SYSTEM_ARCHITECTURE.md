# 03 — System Architecture

## 1. Architectural Style

IARS follows a **Modular Monolith** backend architecture coupled with **out-of-process asynchronous Celery workers**, a **React TypeScript SPA** frontend, **PostgreSQL 16** for transactional relational + JSONB persistence, **Redis 7** as broker/cache, and **AWS S3** for media/resume/export object storage.

- **Inspected Existing State**: A flat, synchronous FastAPI prototype (`routes/`, `services/`, `utils/`, `models/`) writing directly to local disk (`uploads/`, `outputs/`) with no database, no auth, no worker queue, and no frontend.
- **Target State**: Strictly bounded domain modules inside `backend/app/modules/`, sharing a common `core/` and `shared/` foundation, deployed as separate runtime roles (`api`, `worker-media`, `worker-ai`, `worker-notifications`, `beat`) from a unified codebase.

---

## 2. High-Level System Architecture

```mermaid
flowchart TB
    subgraph ClientTier["Client Tier"]
        Browser["React SPA (TypeScript + Vite)"]
        LegacyClient["Legacy API Consumers (/api/*)"]
    end

    subgraph EdgeTier["Edge & Ingress"]
        CF["CloudFront / Route 53 (TLS 1.3)"]
        ALB["AWS Application Load Balancer"]
        Nginx["Nginx Reverse Proxy & Static Assets"]
    end

    subgraph AppTier["Application Tier (Modular Monolith)"]
        API["FastAPI API Service (/api/v1/* + /api/*)"]
        OutboxRelay["Outbox Relay / Celery Beat"]
        WorkerMedia["Celery Worker: media queue (FFmpeg)"]
        WorkerAI["Celery Worker: ai queue (Whisper + Gemini)"]
        WorkerNotify["Celery Worker: notifications queue (SES/SMTP)"]
    end

    subgraph DataTier["Persistence & Messaging"]
        PG["PostgreSQL 16 (RDS Multi-AZ)"]
        Redis["Redis 7 (Broker / Cache / Rate Limit)"]
        S3["AWS S3 (Media, Resumes, Exports)"]
    end

    subgraph ExternalAI["External Services"]
        Groq["Groq Whisper API"]
        Gemini["Google Gemini API"]
        SES["AWS SES / SMTP"]
    end

    Browser --> CF
    CF --> ALB
    LegacyClient --> ALB
    ALB --> Nginx
    Nginx --> API
    Browser -->|"Presigned PUT/GET"| S3

    API --> PG
    API --> Redis
    API --> S3

    OutboxRelay --> PG
    OutboxRelay --> Redis

    Redis --> WorkerMedia
    Redis --> WorkerAI
    Redis --> WorkerNotify

    WorkerMedia --> S3
    WorkerMedia --> PG
    WorkerAI --> S3
    WorkerAI --> PG
    WorkerAI --> Groq
    WorkerAI --> Gemini
    WorkerNotify --> PG
    WorkerNotify --> SES
```

---

## 3. Low-Level Backend Architecture (Modular Monolith)

```mermaid
flowchart LR
    subgraph HTTP["FastAPI HTTP Layer"]
        MW["Middleware (CORS, RequestID, RateLimit, Audit)"]
        Deps["AuthN & RBAC Dependencies"]
        R_Auth["auth router"]
        R_Users["users router"]
        R_Int["interviews router (+ legacy /api/*)"]
        R_Tasks["tasks router"]
        R_Res["resumes router"]
        R_Email["email router"]
        R_Audit["audit router"]
    end

    subgraph Modules["Domain Modules (Service + Repository)"]
        M_Auth["AuthService + TokenRepo"]
        M_Users["UserService + UserRepo"]
        M_Int["InterviewService + InterviewRepo"]
        M_Res["ResumeService + ResumeRepo"]
        M_Tasks["TaskService + OutboxRepo"]
        M_Audit["AuditService + AuditRepo"]
        M_AI["AI Pipeline Orchestrator"]
        M_Notify["EmailService (Jinja2 + SES/SMTP)"]
    end

    subgraph Shared["Shared & Core Infrastructure"]
        DB["SQLAlchemy 2.x Async/Sync + Alembic"]
        Cache["Redis Client"]
        Storage["S3 Storage Client"]
        FFmpeg["FFmpeg / ffprobe Wrapper"]
    end

    MW --> Deps
    Deps --> R_Auth --> M_Auth
    Deps --> R_Users --> M_Users
    Deps --> R_Int --> M_Int
    Deps --> R_Tasks --> M_Tasks
    Deps --> R_Res --> M_Res
    Deps --> R_Email --> M_Tasks
    Deps --> R_Audit --> M_Audit

    M_Auth --> DB
    M_Auth --> Cache
    M_Users --> DB
    M_Int --> DB
    M_Int --> Storage
    M_Int --> M_Tasks
    M_Res --> DB
    M_Res --> Storage
    M_Res --> M_AI
    M_Tasks --> DB
    M_Tasks --> Cache
    M_Audit --> DB

    M_AI --> Storage
    M_AI --> FFmpeg
    M_AI --> DB
    M_Notify --> DB
```

---

## 4. Target Backend Directory Layout

```text
backend/
├── alembic.ini
├── pyproject.toml
├── Dockerfile
├── app/
│   ├── main.py                        # FastAPI app factory, lifespan, routers, exception handlers
│   ├── core/
│   │   ├── config.py                  # Pydantic BaseSettings (env validation)
│   │   ├── database.py                # AsyncEngine (API) & SyncEngine (Celery)
│   │   ├── redis.py                   # Redis connection pools (cache, rate limit)
│   │   ├── security.py                # Argon2id, JWT encode/decode, opaque token hashing
│   │   ├── logging.py                 # Structlog JSON logger + correlation_id contextvar
│   │   ├── exceptions.py              # Domain exceptions & RFC-7807 / unified error handlers
│   │   └── middleware.py              # RequestID, timing, rate limiting, security headers
│   ├── shared/
│   │   ├── base_model.py              # SQLAlchemy declarative base, UUID & timestamp mixins
│   │   ├── pagination.py              # Cursor/offset pagination helpers
│   │   ├── storage/s3_client.py       # boto3/aioboto3 presign, upload, download, delete
│   │   └── media/ffmpeg_wrapper.py    # Subprocess FFmpeg/ffprobe with timeouts & cleanup
│   ├── modules/
│   │   ├── auth/                      # router.py, service.py, schemas.py, models.py, repository.py
│   │   ├── users/                     # router.py, service.py, schemas.py, models.py, repository.py
│   │   ├── interviews/                # router.py, legacy_router.py, service.py, schemas.py, models.py, repository.py
│   │   ├── ai_pipeline/               # orchestrator.py, transcription.py, audio_metrics.py, emotion.py, scorer.py, report.py
│   │   ├── resumes/                   # router.py, service.py, parser.py, matcher.py, schemas.py, models.py, repository.py
│   │   ├── notifications/             # router.py, service.py, templates/, schemas.py
│   │   ├── tasks/                     # router.py, celery_app.py, definitions.py, outbox.py, models.py, repository.py
│   │   └── audit/                     # router.py, service.py, models.py, repository.py, schemas.py
│   └── migrations/                    # Alembic versioned scripts
└── tests/
    ├── unit/
    ├── integration/
    └── contract/
```

---

## 5. Architecture Decision Records (ADRs)

Full ADRs live in `docs/adr/`:

| ADR | Decision | Summary Rationale |
|---|---|---|
| [ADR-001](adr/ADR-001-modular-monolith.md) | **Modular Monolith** | Enforces domain boundaries without distributed microservice latency, ops overhead, or cross-repo drift; allows future extraction of `ai_pipeline`. |
| [ADR-002](adr/ADR-002-postgresql.md) | **PostgreSQL 16** | Combines strict relational ACID guarantees (auth, RBAC, assignments, outbox) with indexed `JSONB` for flexible AI metrics/reports. |
| [ADR-003](adr/ADR-003-jwt-authentication.md) | **JWT + Rotated Refresh Tokens** | Stateless 15-min access JWTs scale horizontally while DB-backed rotated refresh tokens + Redis JTI denylist give instant revocation and theft detection. |
| [ADR-004](adr/ADR-004-celery-task-queue.md) | **Celery + Redis + Outbox** | Eliminates HTTP timeouts during 15–90s FFmpeg/Whisper/Gemini runs, isolates queues, and guarantees zero lost jobs via PostgreSQL Transactional Outbox. |
