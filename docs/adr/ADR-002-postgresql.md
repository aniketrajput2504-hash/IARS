# ADR-002: PostgreSQL as Primary Database

- **Status**: Accepted (Phase 0 Target Architecture)
- **Date**: 2026-12-11
- **Decision Makers**: Senior Software Architect, Project Owner

---

## Context

The existing prototype stores all state on the local filesystem (`backend/uploads/`, `backend/outputs/<session_id>.json`) plus an in-memory `_session_index` dictionary. This causes:
- Data loss on ephemeral container restarts or multi-worker deployments.
- Full directory scans (`os.listdir(OUTPUT_DIR)`) to list sessions.
- Zero ACID guarantees, zero relational integrity, and inability to support users, RBAC assignments, task state tracking, or audit logs.

We need a durable database supporting relational integrity (users, interviews, assignments, tasks, refresh tokens, audit logs) AND semi-structured AI outputs (transcript segments, audio metrics, 8-dimension scores, resume alignment JSON).

## Decision

We will use **PostgreSQL 16** with **SQLAlchemy 2.x** and **Alembic** migrations as the single primary database.

- Normalized relational tables (`users`, `interviews`, `transcripts`, `metrics`, `reports`, `resumes`, `tasks`, `refresh_tokens`, `interview_assignments`, `audit_logs`, `outbox_events`) enforce foreign keys, uniqueness, and lifecycle constraints.
- Semi-structured AI payloads (transcript segments, filler-word breakdowns, dimension scores, resume recommendations) are stored in indexed `JSONB` columns alongside promoted scalar columns (`overall_score`, `recommended_for_role`, `speech_pace_wpm`, `match_score`) for fast SQL filtering and sorting.
- The **Transactional Outbox** pattern (`outbox_events`) relies on PostgreSQL ACID transactions so domain state updates and background task dispatch never diverge.

## Alternatives Considered

| Option | Pros | Cons | Why Rejected |
|---|---|---|---|
| **MongoDB (Document DB)** | Native JSON document storage matching prototype `outputs/*.json` | Weak multi-document ACID ergonomics for RBAC/assignments/outbox, schema drift risk, separate relational patterns | Core domain (users, roles, assignments, tasks, audit logs, token families) is strongly relational |
| **SQLite** | Zero setup, single file | Single-writer locking bottleneck, incompatible with multi-container ECS/API+Celery concurrency, lacks `JSONB`/GIN | Unsuitable for concurrent API + Celery worker writes in production |
| **MySQL 8** | Mature RDBMS | Inferior `JSON` indexing (`JSONB` + GIN in Postgres is stronger), weaker `ENUM`/DDL transactionality | PostgreSQL offers superior `JSONB` + GIN querying and transactional DDL migrations |

## Consequences

### Positive
- Strong ACID consistency for auth, RBAC, task state transitions, and outbox events.
- Hybrid relational + `JSONB` modeling eliminates the need to operate a second NoSQL database.
- Managed AWS RDS PostgreSQL provides automated backups, Multi-AZ failover, and point-in-time recovery.

### Negative & Mitigations
- **Risk**: Large transcripts or raw metrics could bloat primary table pages.  
  **Mitigation**: Keep heavy binary media in S3 and isolate `transcripts`, `metrics`, and `reports` in dedicated 1:1/1:N tables rather than embedding everything in `interviews`.
- **Risk**: Schema changes require careful coordination between API and Celery workers during rolling deploys.  
  **Mitigation**: Use expand-and-contract Alembic migrations tested in CI before deployment.
