# 09 — Asynchronous Task Processing Design

> **Current Prototype State**: Zero background workers. `POST /api/analyze/` and `POST /api/email/send` execute synchronously inside FastAPI HTTP handlers.  
> **Target State**: **Celery 5** + **Redis 7** + PostgreSQL **`tasks` & `outbox_events`** (Transactional Outbox), enabling non-blocking `202 Accepted` API responses, isolated worker queues, stage progress tracking, retries, and Dead-Letter Queue (DLQ) recovery.

---

## 1. Queue Topology & Worker Pools

| Queue Name | Worker Pool | Workload Profile | Concurrency / Scaling |
|---|---|---|---|
| **`media`** | `worker-media` | FFmpeg audio extraction, video frame sampling, audio chunking, S3 media download | CPU/disk-bound; low concurrency per pod (`--concurrency=2`), autoscales on queue depth |
| **`ai`** | `worker-ai` | Groq Whisper transcription, audio metrics, Gemini Vision/Text scoring, resume matching | Network/API-bound; moderate concurrency (`--concurrency=4` or gevent/threads), rate-limit aware |
| **`notifications`** | `worker-notify` | Jinja2 HTML rendering, PDF export generation, AWS SES / SMTP delivery | Lightweight IO; `--concurrency=4` |
| **`maintenance`** | `worker-maint` + `beat` | Transactional outbox relay, S3 deleted-object purge, stale pending upload cleanup, stuck task reaper | Singleton Beat + 1–2 maintenance workers |
| **`dlq`** | Manual / Admin inspection | Exhausted tasks routed after `max_attempts` for inspection and `POST /api/v1/tasks/{task_id}/retry` | No auto-consumer; monitored by alerts |

---

## 2. Asynchronous Task Processing Flow

```mermaid
flowchart LR
    API["FastAPI Endpoint (POST /analyze or /email/send)"] --> TX["PostgreSQL Transaction"]
    subgraph TX["Atomic DB Commit"]
        T1["INSERT/UPDATE tasks (status='queued')"]
        T2["INSERT outbox_events (status='pending')"]
        T3["UPDATE interviews (status='queued')"]
    end

    TX -->|"202 Accepted {task_id}"| Client["React SPA / Client"]
    Relay["Outbox Relay (Immediate trigger + Beat 1s sweep)"] -->|"FOR UPDATE SKIP LOCKED"| T2
    Relay -->|"Publish task message"| Redis["Redis Broker (media / ai / notifications)"]
    Relay -->|"Mark dispatched"| T2

    Redis --> W_Media["worker-media (FFmpeg)"]
    W_Media -->|"Stage: transcription -> metrics -> scoring"| W_AI["worker-ai (Groq + Gemini)"]
    W_AI -->|"Update tasks progress_pct & status"| PG["PostgreSQL"]
    W_AI -->|"Success"| Done["tasks.status = completed"]
    W_AI -->|"Transient Error (429/5xx)"| Retry["Exponential Backoff + Jitter"]
    Retry --> Redis
    W_AI -->|"Max Retries Exhausted"| DLQ["status = dead_lettered + dlq"]
    Client -->|"Poll GET /api/v1/tasks/{task_id}"| API
```

---

## 3. Transactional Outbox Pattern

Why use `outbox_events` instead of calling `celery_task.delay()` directly inside the FastAPI route?
- Calling `.delay()` **before** `db.commit()` risks the worker starting before the PostgreSQL row is visible.
- Calling `.delay()` **after** `db.commit()` risks losing the job forever if Redis blips or the API pod crashes between commit and publish.
- **Solution**: Insert `outbox_events` inside the exact same PostgreSQL transaction as `tasks` and `interviews`. An opportunistic post-commit hook triggers immediate relay, while a Celery Beat sweep (`every 2s`) picks up any `pending` events using `SELECT ... FOR UPDATE SKIP LOCKED` and marks them `dispatched`.

---

## 4. State Machine, Idempotency & Retries

### 4.1 Task Lifecycle States
- `queued` -> `processing` -> `completed`
- `processing` -> `queued` (during automatic retry backoff)
- `processing` -> `failed` -> `dead_lettered` (after `max_attempts = 3`)
- `dead_lettered` / `failed` -> `queued` (via `POST /api/v1/tasks/{task_id}/retry`)

### 4.2 Idempotency Guarantees
1. **API Enqueue Deduplication**: `POST /api/v1/interviews/{session_id}/analyze` checks if an active (`queued` or `processing`) `interview_analysis` task already exists for `interview_id` (or matching `idempotency_key`), returning `409 ANALYSIS_ALREADY_IN_PROGRESS` or the existing `task_id` safely.
2. **Worker Step Upserts**: Persisting `transcripts` and `metrics` uses PostgreSQL `ON CONFLICT (interview_id) DO UPDATE`, ensuring task retries never create duplicate rows.

### 4.3 Retry Policy & Timeouts
- `acks_late = True` and `task_reject_on_worker_lost = True` so crashed workers do not drop in-flight jobs.
- Retried exceptions: `groq.RateLimitError`, `groq.APIConnectionError`, `google.genai.errors.ServerError`, `botocore.exceptions.EndpointConnectionError`, `smtplib.SMTPException`, `TimeoutError`.
- Non-retried permanent errors (fail fast): `InvalidMediaError`, `UnsupportedCodecError`, `EmptyTranscriptError`.
- Backoff: `countdown = min(300, (2 ** attempt) * 5 + random.uniform(0, 5))`.
- Soft/Hard Time Limits: `soft_time_limit = 300s`, `time_limit = 360s` for `ai` tasks; `600s / 660s` for `media` tasks.
- **Stuck Task Reaper (Beat every 5 min)**: Marks tasks stuck in `processing` beyond `15 minutes` without heartbeat as `failed` and alerts ops.
