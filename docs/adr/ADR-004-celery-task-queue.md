# ADR-004: Celery with Redis and Transactional Outbox for Async Task Processing

- **Status**: Accepted (Phase 0 Target Architecture)
- **Date**: 2026-12-11
- **Decision Makers**: Senior Software Architect, Project Owner

---

## Context

In the existing prototype, `POST /api/analyze/` synchronously executes:
1. FFmpeg audio extraction (for video files)
2. Groq Whisper API transcription
3. Audio metrics computation (`pydub`)
4. FFmpeg frame extraction + up to 5 sequential Gemini Vision calls
5. Gemini transcript evaluation
6. Report JSON assembly and disk write

This takes 15–90+ seconds in a single HTTP request, causing:
- Reverse proxy / browser timeouts (Nginx/ALB default 60s timeout).
- Event-loop contention and thread exhaustion under concurrent requests.
- No retry logic for transient Groq/Gemini 429/5xx failures, no progress tracking, and partial-failure orphan files.

## Decision

We will adopt **Celery 5** with **Redis 7** as the message broker and result backend, combined with a **PostgreSQL `tasks` state table** and a **Transactional Outbox (`outbox_events`)** for reliable dispatch.

- `POST /api/v1/interviews/{session_id}/analyze` and `POST /api/v1/email/send` persist a `tasks` row and an `outbox_events` row in the same PostgreSQL transaction, returning `202 Accepted` with `task_id` immediately.
- Dedicated Celery queues isolate workloads:
  - `media`: FFmpeg audio/frame extraction (CPU/IO bound)
  - `ai`: Whisper transcription, audio metrics, emotion detection, Gemini scoring, resume matching (API/network bound)
  - `notifications`: Jinja2 rendering and SMTP/SES delivery
  - `maintenance`: Outbox relay, stale upload cleanup, S3 purge, stuck-task recovery
- Tasks are idempotent, state-tracked in `tasks` (`queued` -> `processing` -> `completed` / `failed` / `dead_lettered`), and configured with exponential backoff + jitter and Dead-Letter Queue (DLQ) routing.

## Alternatives Considered

| Option | Pros | Cons | Why Rejected |
|---|---|---|---|
| **FastAPI `BackgroundTasks`** | Built into FastAPI, zero extra infra | Runs inside API process (OOM/CPU starves HTTP handlers), lost on container restart, no retries/DLQ/queue isolation | Unsafe for heavy FFmpeg/AI workloads in production |
| **AWS SQS + Lambda** | Serverless scaling | Poor fit for long-running FFmpeg binary processing (Lambda tmp/timeout limits), diverges local dev from prod | Celery + Redis runs identically in Docker Compose locally and ECS Fargate in AWS |
| **Dramatiq / RQ / ARQ** | Lighter API than Celery | Smaller ecosystem for complex chains/chords, beat scheduling, and multi-queue routing | Celery is battle-tested in Python/FastAPI stacks and explicitly aligned with target architecture |

## Consequences

### Positive
- Sub-100ms API response times (`202 Accepted`) for analysis and email triggers.
- Independent horizontal scaling of API servers vs. media/AI Celery workers.
- Zero lost jobs between DB commit and broker enqueue thanks to the Transactional Outbox.

### Negative & Mitigations
- **Risk**: Operational overhead of running Redis, Celery workers, and Celery Beat.  
  **Mitigation**: Package API, Worker, and Beat from the same Docker image with healthchecks and Flower/Prometheus monitoring.
- **Risk**: Outbox polling adds slight latency (e.g., 500ms–1s) before task pickup.  
  **Mitigation**: Trigger immediate opportunistic dispatch after commit with the Beat relay serving as the guaranteed fallback sweep.
