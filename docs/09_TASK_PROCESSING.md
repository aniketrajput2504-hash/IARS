# 09 — Asynchronous Task Processing & Transactional Outbox Design

> **Phase 4 Status**: **Implementation Complete — Live Integration Verification Blocked**  
> Celery 5, Redis 7 configuration, PostgreSQL `tasks` & `outbox_events` (`0002_phase4_tasks_leases`), independent `OutboxRelayService`, API endpoints (`POST /analyze`, `GET /tasks/{task_id}`, `POST /tasks/{task_id}/retry`, legacy `POST /api/analyze/`), maintenance/reaper tasks, and Phase 5 pipeline ports are implemented and verified with preliminary SQLite/mocked tests.

---

## 1. Queue Topology & Worker Pools

| Queue Name | Worker Pool | Workload Profile | Concurrency / Scaling |
|---|---|---|---|
| **`media`** | `worker-media` | FFmpeg audio extraction, video frame sampling, audio chunking (`iars.tasks.extract_media`) | CPU/disk-bound; `--concurrency=2`, independent horizontal scaling |
| **`ai`** | `worker-ai` | Interview analysis orchestration, Whisper & LLM scoring (`iars.tasks.analyze_interview`, `iars.tasks.score_interview`) | IO/API-bound; `--concurrency=2` (tunable via `CELERY_WORKER_CONCURRENCY`) |
| **`notifications`** | `worker-ai` / `worker-notify` | Email rendering & SES/SMTP delivery (`iars.tasks.send_notification`) | Lightweight IO |
| **`maintenance`** | `worker-maintenance` + `beat` | S3 purge (`iars.tasks.purge_deleted_interview_s3`), stuck-task reaper, outbox claim recovery, temp cleanup, stale upload cleanup | Singleton Beat + `--concurrency=1` |
| **`dlq`** | Inspection sink (`iars.dlq`) | Terminal failures after `max_attempts` or permanent errors (`iars.tasks.record_dead_letter`) | Explicitly routed; no auto-retry |

---

## 2. Task Submission & Outbox Publication Diagram

```mermaid
sequenceDiagram
    actor User as Admin / Assigned Interviewer
    participant API as FastAPI (/analyze or /api/analyze/)
    participant PG as PostgreSQL (tasks, outbox_events, interviews)
    participant Relay as Independent OutboxRelayService
    participant Redis as Redis 7 Broker

    User->>API: POST /api/v1/interviews/{session_id}/analyze
    API->>API: AuthN (HS256 JWT) + RBAC + InterviewAccessChecker
    API->>PG: Verify interview exists & status != pending_upload
    API->>PG: Check idempotency_key & active task conflict
    API->>PG: BEGIN TX: INSERT tasks (queued) + INSERT outbox_events (pending) + UPDATE interviews (queued)
    PG-->>API: COMMIT (Atomic)
    API-->>User: 202 Accepted {task_id, session_id, status: "queued", progress: 0}

    loop Independent Poll (OUTBOX_POLL_INTERVAL_SECONDS)
        Relay->>PG: SELECT pending/expired-claim outbox_events FOR UPDATE SKIP LOCKED
        Relay->>PG: UPDATE status='claimed', claimed_by, claim_expires_at -> COMMIT
        Relay->>Redis: celery_app.send_task(event_type, queue, task_id=deterministic_id)
        alt Publish Succeeds
            Relay->>PG: UPDATE outbox_events SET status='dispatched', processed_at=now
            Relay->>PG: UPDATE tasks SET celery_task_id=deterministic_id
        else Broker Unreachable
            Relay->>PG: UPDATE status='pending', retry_count+=1, available_at=now+backoff
        end
    end
```

---

## 3. Worker Execution, Retry & DLQ Diagram

```mermaid
flowchart TD
    Pick["Celery Worker Consumes Message (acks_late=True)"] --> Claim{"Atomic DB Claim: status IN ('queued','retrying')?"}
    Claim -- "0 rows (duplicate/cancelled)" --> Skip["Return skipped (idempotent no-op)"]
    Claim -- "1 row claimed" --> CheckDel{"Interview deleted_at IS NULL?"}
    CheckDel -- "No (deleted)" --> Cancel["Mark task cancelled & return skipped"]
    CheckDel -- "Yes" --> Run["Execute AnalysisWorkflowOrchestrator (Ports)"]
    Run --> Heartbeat["Persist stage, progress_pct, heartbeat_at, lease_expires_at"]
    Heartbeat --> Success{"All stages succeeded?"}
    Success -- "Yes" --> ReCheckDel{"Interview still active?"}
    ReCheckDel -- "No" --> Cancel
    ReCheckDel -- "Yes" --> Complete["UPDATE tasks status='completed', progress=100 & interviews='completed'"]
    Success -- "Transient Error" --> CheckRetry{"attempt_count < max_attempts (3)?"}
    CheckRetry -- "Yes" --> Retrying["Set status='retrying' -> 'queued', schedule exponential backoff + jitter"]
    CheckRetry -- "No (exhausted)" --> DLQ["Set status='dead_lettered', interview='failed', publish to dlq"]
    Success -- "Permanent Error" --> Failed["Set status='failed', interview='failed', publish to dlq"]
```

---

## 4. Crash Recovery & Maintenance Diagram

```mermaid
flowchart LR
    Beat["Celery Beat Scheduler"] --> Reaper["reap_stuck_tasks (every 60s)"]
    Beat --> OutboxRec["recover_outbox_events (every 30s)"]
    Beat --> TempClean["cleanup_worker_temp_files (every 15m)"]
    Beat --> StaleUp["cleanup_stale_pending_uploads (every 30m)"]

    Reaper --> FindExpired["Find tasks: status='processing' AND lease_expires_at <= now"]
    FindExpired --> Guard{"attempt_count + 1 < max_attempts?"}
    Guard -- "Yes" --> Requeue["Atomic UPDATE status='queued' + INSERT new outbox_event"]
    Guard -- "No" --> Exhaust["Atomic UPDATE status='dead_lettered' + route to dlq"]

    OutboxRec --> ReleaseClaim["Release expired outbox claims (claim_expires_at <= now) -> pending"]
    TempClean --> RemoveOld["Remove expired job_* dirs strictly inside WORKER_TEMP_DIR"]
```

---

## 5. Task Lifecycle State Machine

```text
QUEUED
  |
  +--> PROCESSING
  |      |
  |      +--> COMPLETED
  |      +--> RETRYING --> QUEUED
  |      +--> FAILED -------+
  |      +--> DEAD_LETTERED +--> (Manual POST /api/v1/tasks/{task_id}/retry) --> QUEUED
  |      +--> CANCELLED
  |
  +--> CANCELLED (e.g. interview deleted before worker pickup)
```

---

## 6. Reliability & Concurrency Safeguards

1. **PostgreSQL as Authoritative State**: `tasks` and `outbox_events` store all durable progress, attempts, heartbeats, leases, and sanitized error messages; Redis is strictly an ephemeral broker/result cache.
2. **Independent Outbox Relay**: `app.modules.tasks.outbox_relay` polls PostgreSQL independently of Redis health, claiming rows with `FOR UPDATE SKIP LOCKED` + time-bounded `claim_expires_at` leases so crashed relays are recovered automatically and concurrent relays never process the same claim.
3. **Concurrent Submission Safety**: Partial unique index `uq_tasks_active_interview_type` (`WHERE interview_id IS NOT NULL AND status IN ('queued','processing','retrying')`) prevents duplicate active analysis tasks even under simultaneous requests (`409 ANALYSIS_ALREADY_IN_PROGRESS`).
4. **Deleted Interview Protection**: `DELETE /api/v1/interviews/{session_id}` cancels queued tasks, enqueues idempotent `s3_purge` via outbox, and worker completion re-checks `interview.deleted_at IS NULL` so late results never restore deleted interviews.
5. **Phase 5 AI Pipeline Integration (`P5-T1`–`P5-T5`)**:
   - `build_default_orchestrator` wires `S3MediaStorageAdapter`, `MediaProcessorService` (magic-byte + `ffprobe` + configurable chunking), `GroqWhisperTranscriptionService`, `DeterministicMetricsService`, `GeminiInterviewScorer` (`google-genai`), and `SqlAlchemyReportPersistenceAdapter`.
   - **Stage Progress Mapping**: `0%` (`queued`) -> `10%` (`media_downloaded`) -> `20%` (`audio_extraction`) -> `50%` (`transcription`) -> `65%` (`communication_metrics`) -> `85%` (`ai_scoring`) -> `95%` (`report_generation`) -> `100%` (`completed`, committed only after both canonical DB `Report` and S3 PDF export succeed).
   - **Lease Ownership & Safe Checkpoints**: `SqlAlchemyReportPersistenceAdapter` verifies active `worker_id` + unexpired `lease_expires_at` and non-deleted `Interview` before every intermediate or final persistence write (`StaleWorkerError` aborts without overwriting a newer worker). `load_checkpoint()` reuses `Transcript` and `Metric` rows only when `media_version`, `whisper_model`, and `metrics_algorithm_version` match.
