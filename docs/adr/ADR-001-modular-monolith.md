# ADR-001: Modular Monolith Architecture

- **Status**: Accepted (Phase 0 Target Architecture)
- **Date**: 2026-12-11
- **Decision Makers**: Senior Software Architect, Project Owner

---

## Context

The existing prototype (`C:\Coding\hackathon\new\pseudo-iras\interview-intelligence`) is a flat FastAPI application (`routes/`, `services/`, `utils/`, `models/`) with no persistence layer, no authentication, and synchronous execution of heavy media/AI operations inside HTTP request handlers.

As we upgrade the system to support PostgreSQL, Celery async workers, S3 storage, RBAC, and a React frontend, we must choose an application structure that:
1. Enforces clear domain boundaries (Auth, Users, Interviews, AI Pipeline, Resumes, Notifications, Audit).
2. Avoids premature distributed-systems overhead (network hops, service discovery, distributed transactions, multi-repo CI) for a small engineering team.
3. Allows future extraction of compute-heavy AI/media pipelines into independent services if scaling demands it.

## Decision

We will adopt a **Modular Monolith** in FastAPI (`backend/app/modules/<domain>`), paired with **out-of-process Celery workers** importing the same domain service/repository layer.

- Each domain module owns its routers, Pydantic schemas, SQLAlchemy models, repositories, and service interfaces.
- Cross-module interactions happen through well-defined Python service contracts or transactional outbox events, never ad-hoc cross-module table mutations.
- FastAPI serves synchronous control-plane requests (`auth`, `users`, `interviews`, `tasks`, `resumes`, `audit`), while Celery workers execute long-running media/AI/email jobs asynchronously.

## Alternatives Considered

| Option | Pros | Cons | Why Rejected |
|---|---|---|---|
| **Microservices (Auth, Media, AI, Resume, Email as separate services)** | Independent deployment & scaling per service | Distributed tracing complexity, network latency, schema sync overhead, costly AWS infrastructure | Over-engineered for current team size and traffic; premature distribution slows delivery |
| **Unstructured Flat FastAPI App (extending prototype as-is)** | Zero initial refactoring | Tight coupling, circular imports, hard to test modules independently, unsafe shared state | Already causes maintainability issues (e.g., mixed AI logic and direct filesystem coupling) |

## Consequences

### Positive
- Single repository, single Docker image build (reused by API and Worker with different entrypoints), and single Alembic migration history.
- ACID transactions across domain entities and the `outbox_events` table in PostgreSQL.
- Strict module folder boundaries make extracting an `ai_pipeline` microservice straightforward later if GPU/throughput isolation is needed.

### Negative & Mitigations
- **Risk**: Developers may bypass module boundaries via direct ORM imports across modules.  
  **Mitigation**: Enforce import boundaries in code reviews and `import-linter` CI checks (Phase 8).
- **Risk**: Single runtime environment must hold both web and worker dependencies unless split in Docker targets.  
  **Mitigation**: Use multi-stage Docker builds or separate requirements/extras (`api` vs `worker`) sharing `app/` core.
