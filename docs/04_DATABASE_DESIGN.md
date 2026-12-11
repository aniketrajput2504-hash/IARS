# 04 — Database Design

> **Current Prototype State**: No database exists. The prototype stores JSON files in `backend/outputs/<session_id>.json`, media in `backend/uploads/`, and maintains an ephemeral in-memory `_session_index` dict in `backend/utils/file_handler.py`.  
> **Target State**: **PostgreSQL 16** managed via **SQLAlchemy 2.x** and **Alembic** migrations, comprising **7 core domain tables** and **4 supporting tables** (11 tables total).

---

## 1. Entity Relationship Diagram

```mermaid
erDiagram
    users ||--o{ refresh_tokens : "owns"
    users ||--o{ interviews : "creates / owns"
    users ||--o{ resumes : "uploads"
    users ||--o{ interview_assignments : "assigned_to"
    users ||--o{ audit_logs : "actor"
    users ||--o{ tasks : "triggers"

    interviews ||--o| transcripts : "has_latest"
    interviews ||--o| metrics : "has_latest"
    interviews ||--o{ reports : "generates"
    interviews ||--o{ resumes : "linked_to"
    interviews ||--o{ tasks : "processed_by"
    interviews ||--o{ interview_assignments : "has_reviewers"

    users {
        uuid id PK
        varchar email UK
        varchar password_hash
        varchar full_name
        varchar role
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    refresh_tokens {
        uuid id PK
        uuid user_id FK
        uuid family_id
        varchar token_hash UK
        timestamptz expires_at
        timestamptz revoked_at
        uuid replaced_by_id
        varchar ip_address
        varchar user_agent
        timestamptz created_at
    }

    interviews {
        uuid id PK
        uuid session_id UK
        uuid owner_id FK
        varchar candidate_name
        varchar candidate_email
        varchar job_role
        varchar experience_level
        varchar media_type
        varchar s3_bucket
        varchar s3_key
        varchar original_filename
        bigint file_size_bytes
        varchar file_sha256
        varchar status
        timestamptz deleted_at
        timestamptz created_at
        timestamptz updated_at
    }

    interview_assignments {
        uuid id PK
        uuid interview_id FK
        uuid user_id FK
        varchar assignment_role
        uuid assigned_by FK
        timestamptz created_at
    }

    transcripts {
        uuid id PK
        uuid interview_id FK
        text full_text
        jsonb segments_json
        varchar language
        varchar provider
        varchar model_name
        integer word_count
        double duration_seconds
        timestamptz created_at
    }

    metrics {
        uuid id PK
        uuid interview_id FK
        double speech_pace_wpm
        double filler_rate_pct
        integer total_filler_words
        integer pause_count
        double total_pause_seconds
        double vocabulary_ttr
        varchar primary_emotion
        varchar confidence_signal
        jsonb filler_breakdown_json
        jsonb audio_metrics_json
        jsonb emotion_profile_json
        timestamptz created_at
    }

    reports {
        uuid id PK
        uuid interview_id FK
        integer version
        integer overall_score
        boolean recommended_for_role
        varchar model_name
        text summary_text
        jsonb dimension_scores_json
        jsonb strengths_json
        jsonb weaknesses_json
        jsonb improvement_tips_json
        jsonb full_payload_json
        timestamptz created_at
    }

    resumes {
        uuid id PK
        uuid interview_id FK
        uuid uploaded_by FK
        varchar s3_key
        varchar original_filename
        varchar job_role
        text job_description
        text extracted_text
        double match_score
        jsonb matched_skills_json
        jsonb missing_skills_json
        jsonb recommendations_json
        jsonb evaluation_json
        timestamptz created_at
    }

    tasks {
        uuid id PK
        uuid interview_id FK
        uuid triggered_by FK
        varchar task_type
        varchar celery_task_id UK
        varchar idempotency_key UK
        varchar status
        varchar current_stage
        integer progress_pct
        integer attempt_count
        integer max_attempts
        text error_message
        jsonb metadata_json
        timestamptz started_at
        timestamptz completed_at
        timestamptz created_at
        timestamptz updated_at
    }

    audit_logs {
        uuid id PK
        uuid actor_id FK
        varchar actor_role
        varchar action
        varchar resource_type
        uuid resource_id
        varchar status
        varchar ip_address
        varchar request_id
        jsonb details_json
        timestamptz created_at
    }

    outbox_events {
        uuid id PK
        varchar aggregate_type
        uuid aggregate_id
        varchar event_type
        varchar queue_name
        jsonb payload_json
        varchar status
        integer retry_count
        text last_error
        timestamptz available_at
        timestamptz processed_at
        timestamptz created_at
    }
```

---

## 2. Core Tables (7 Required)

### 2.1 `users`
Stores authenticated platform identities and global role assignments.
- **Columns**:
  - `id` (`UUID`, PK, default `gen_random_uuid()`)
  - `email` (`VARCHAR(320)`, `NOT NULL`, `UNIQUE`, stored lowercase)
  - `password_hash` (`VARCHAR(255)`, `NOT NULL` — Argon2id PHC string)
  - `full_name` (`VARCHAR(150)`, `NOT NULL`)
  - `role` (`VARCHAR(32)`, `NOT NULL`, `CHECK (role IN ('admin','recruiter','interviewer','candidate'))`)
  - `is_active` (`BOOLEAN`, `NOT NULL`, default `TRUE`)
  - `last_login_at` (`TIMESTAMPTZ`, nullable)
  - `created_at` (`TIMESTAMPTZ`, `NOT NULL`, default `now()`)
  - `updated_at` (`TIMESTAMPTZ`, `NOT NULL`, default `now()`)
- **Indexes**: `UNIQUE (lower(email))`, `INDEX (role, is_active)`.

### 2.2 `interviews`
Represents an interview session and its uploaded media reference (replaces prototype `session_id` filesystem lookup).
- **Columns**:
  - `id` (`UUID`, PK)
  - `session_id` (`UUID`, `NOT NULL`, `UNIQUE` — preserves backward-compatible `session_id` identifier)
  - `owner_id` (`UUID`, FK -> `users.id` `ON DELETE RESTRICT`, `NOT NULL`)
  - `candidate_id` (`UUID`, FK -> `users.id` `ON DELETE SET NULL`, nullable)
  - `candidate_name` (`VARCHAR(150)`, nullable)
  - `candidate_email` (`VARCHAR(320)`, nullable)
  - `job_role` (`VARCHAR(150)`, `NOT NULL`, default `'Software Engineer'`)
  - `experience_level` (`VARCHAR(32)`, `NOT NULL`, default `'mid'`, `CHECK (experience_level IN ('junior','mid','senior','lead'))`)
  - `media_type` (`VARCHAR(16)`, `NOT NULL`, `CHECK (media_type IN ('audio','video'))`)
  - `s3_bucket` (`VARCHAR(128)`, `NOT NULL`)
  - `s3_key` (`VARCHAR(512)`, `NOT NULL`, `UNIQUE`)
  - `original_filename` (`VARCHAR(255)`, `NOT NULL`)
  - `content_type` (`VARCHAR(128)`, `NOT NULL`)
  - `file_size_bytes` (`BIGINT`, `NOT NULL`, `CHECK (file_size_bytes > 0)`)
  - `file_sha256` (`CHAR(64)`, nullable)
  - `status` (`VARCHAR(32)`, `NOT NULL`, `CHECK (status IN ('pending_upload','uploaded','queued','processing','completed','failed','deleted'))`)
  - `deleted_at` (`TIMESTAMPTZ`, nullable — soft delete support)
  - `created_at` (`TIMESTAMPTZ`, `NOT NULL`)
  - `updated_at` (`TIMESTAMPTZ`, `NOT NULL`)
- **Indexes**: `UNIQUE (session_id)`, `INDEX (owner_id, status, created_at DESC)`, `INDEX (candidate_id)` WHERE `deleted_at IS NULL`.

### 2.3 `transcripts`
Stores speech-to-text transcripts and timestamped Whisper segments (previously embedded inside `outputs/*.json`).
- **Columns**:
  - `id` (`UUID`, PK)
  - `interview_id` (`UUID`, FK -> `interviews.id` `ON DELETE CASCADE`, `NOT NULL`, `UNIQUE`)
  - `full_text` (`TEXT`, `NOT NULL`)
  - `segments_json` (`JSONB`, `NOT NULL`, default `'[]'::jsonb` — segment `start`, `end`, `text`, `avg_logprob`)
  - `language` (`VARCHAR(16)`, `NOT NULL`, default `'en'`)
  - `provider` (`VARCHAR(32)`, `NOT NULL`, default `'groq'`)
  - `model_name` (`VARCHAR(64)`, `NOT NULL`, default `'whisper-large-v3'`)
  - `word_count` (`INTEGER`, `NOT NULL`, default `0`)
  - `duration_seconds` (`DOUBLE PRECISION`, `NOT NULL`, default `0.0`)
  - `created_at` (`TIMESTAMPTZ`, `NOT NULL`)
- **Indexes**: `UNIQUE (interview_id)`.

### 2.4 `metrics`
Stores deterministic linguistic, acoustic, and emotional signals per interview.
- **Columns**:
  - `id` (`UUID`, PK)
  - `interview_id` (`UUID`, FK -> `interviews.id` `ON DELETE CASCADE`, `NOT NULL`, `UNIQUE`)
  - `speech_pace_wpm` (`DOUBLE PRECISION`, `NOT NULL`, default `0.0`)
  - `filler_rate_pct` (`DOUBLE PRECISION`, `NOT NULL`, default `0.0`)
  - `total_filler_words` (`INTEGER`, `NOT NULL`, default `0`)
  - `pause_count` (`INTEGER`, `NOT NULL`, default `0`)
  - `total_pause_seconds` (`DOUBLE PRECISION`, `NOT NULL`, default `0.0`)
  - `vocabulary_ttr` (`DOUBLE PRECISION`, `NOT NULL`, default `0.0`)
  - `primary_emotion` (`VARCHAR(64)`, `NOT NULL`, default `'neutral'`)
  - `confidence_signal` (`VARCHAR(32)`, `NOT NULL`, default `'medium'`)
  - `filler_breakdown_json` (`JSONB`, `NOT NULL`, default `'{}'::jsonb`)
  - `audio_metrics_json` (`JSONB`, `NOT NULL`, default `'{}'::jsonb`)
  - `emotion_profile_json` (`JSONB`, `NOT NULL`, default `'{}'::jsonb`)
  - `created_at` (`TIMESTAMPTZ`, `NOT NULL`)
- **Indexes**: `UNIQUE (interview_id)`, `INDEX (speech_pace_wpm)`.

### 2.5 `reports`
Stores versioned LLM evaluation outputs and assembled presentation reports.
- **Columns**:
  - `id` (`UUID`, PK)
  - `interview_id` (`UUID`, FK -> `interviews.id` `ON DELETE CASCADE`, `NOT NULL`)
  - `version` (`INTEGER`, `NOT NULL`, default `1`)
  - `overall_score` (`INTEGER`, `NOT NULL`, `CHECK (overall_score BETWEEN 0 AND 100)`)
  - `recommended_for_role` (`BOOLEAN`, `NOT NULL`, default `FALSE`)
  - `model_name` (`VARCHAR(64)`, `NOT NULL`)
  - `prompt_version` (`VARCHAR(32)`, `NOT NULL`, default `'v1'`)
  - `summary_text` (`TEXT`, `NOT NULL`)
  - `dimension_scores_json` (`JSONB`, `NOT NULL` — 8 dimensions 1–10)
  - `strengths_json` (`JSONB`, `NOT NULL`)
  - `weaknesses_json` (`JSONB`, `NOT NULL`)
  - `improvement_tips_json` (`JSONB`, `NOT NULL`)
  - `full_payload_json` (`JSONB`, `NOT NULL`)
  - `created_at` (`TIMESTAMPTZ`, `NOT NULL`)
- **Indexes**: `UNIQUE (interview_id, version)`, `INDEX (overall_score DESC)`, `GIN (dimension_scores_json)`.

### 2.6 `resumes`
Persists uploaded resumes, extracted text, and ATS/interview alignment scores.
- **Columns**:
  - `id` (`UUID`, PK)
  - `interview_id` (`UUID`, FK -> `interviews.id` `ON DELETE SET NULL`, nullable — nullable for standalone `/upload-and-match`)
  - `uploaded_by` (`UUID`, FK -> `users.id` `ON DELETE RESTRICT`, `NOT NULL`)
  - `s3_bucket` (`VARCHAR(128)`, `NOT NULL`)
  - `s3_key` (`VARCHAR(512)`, `NOT NULL`)
  - `original_filename` (`VARCHAR(255)`, `NOT NULL`)
  - `job_role` (`VARCHAR(150)`, `NOT NULL`)
  - `job_description` (`TEXT`, nullable)
  - `extracted_text` (`TEXT`, nullable)
  - `match_score` (`DOUBLE PRECISION`, `CHECK (match_score BETWEEN 0 AND 100)`)
  - `matched_skills_json` (`JSONB`, `NOT NULL`, default `'[]'::jsonb`)
  - `missing_skills_json` (`JSONB`, `NOT NULL`, default `'[]'::jsonb`)
  - `recommendations_json` (`JSONB`, `NOT NULL`, default `'[]'::jsonb`)
  - `evaluation_json` (`JSONB`, `NOT NULL`, default `'{}'::jsonb`)
  - `created_at` (`TIMESTAMPTZ`, `NOT NULL`)
- **Indexes**: `INDEX (interview_id)`, `INDEX (uploaded_by, created_at DESC)`.

### 2.7 `tasks`
Tracks asynchronous Celery job lifecycle, stage progress, worker leases, and idempotency (`0001_initial_schema` + `0002_phase4_tasks_leases`).
- **Columns**:
  - `id` (`UUID`, PK)
  - `interview_id` (`UUID`, FK -> `interviews.id` `ON DELETE CASCADE`, nullable)
  - `triggered_by` (`UUID`, FK -> `users.id` `ON DELETE SET NULL`, nullable)
  - `task_type` (`VARCHAR(48)`, `NOT NULL`, `CHECK (task_type IN ('interview_analysis','resume_match','email_report','s3_purge'))`)
  - `celery_task_id` (`VARCHAR(128)`, `UNIQUE`, nullable)
  - `idempotency_key` (`VARCHAR(128)`, `UNIQUE`, nullable)
  - `status` (`VARCHAR(32)`, `NOT NULL`, `CHECK (status IN ('queued','processing','retrying','completed','failed','dead_lettered','cancelled'))`)
  - `current_stage` (`VARCHAR(64)`, nullable)
  - `progress_pct` (`INTEGER`, `NOT NULL`, default `0`, `CHECK (progress_pct BETWEEN 0 AND 100)`)
  - `attempt_count` (`INTEGER`, `NOT NULL`, default `0`)
  - `max_attempts` (`INTEGER`, `NOT NULL`, default `3`)
  - `worker_id` (`VARCHAR(128)`, nullable)
  - `heartbeat_at` (`TIMESTAMPTZ`, nullable)
  - `lease_expires_at` (`TIMESTAMPTZ`, nullable)
  - `error_message` (`TEXT`, nullable)
  - `metadata_json` (`JSONB`, `NOT NULL`, default `'{}'::jsonb`)
  - `started_at` (`TIMESTAMPTZ`, nullable)
  - `completed_at` (`TIMESTAMPTZ`, nullable)
  - `created_at` (`TIMESTAMPTZ`, `NOT NULL`)
  - `updated_at` (`TIMESTAMPTZ`, `NOT NULL`)
- **Indexes**: `INDEX (interview_id, created_at DESC)`, `INDEX (status, updated_at)`, `INDEX ix_tasks_processing_lease (lease_expires_at) WHERE status = 'processing'`, `UNIQUE INDEX uq_tasks_active_interview_type (interview_id, task_type) WHERE interview_id IS NOT NULL AND status IN ('queued','processing','retrying')`.

---

## 3. Supporting Tables (4 Required)

### 3.1 `refresh_tokens`
Supports JWT refresh rotation, device/session visibility, and token-theft family revocation.
- **Columns**: `id` (UUID PK), `user_id` (FK -> `users.id` `ON DELETE CASCADE`), `family_id` (UUID, indexed), `token_hash` (CHAR(64) UNIQUE SHA-256), `expires_at` (TIMESTAMPTZ), `revoked_at` (TIMESTAMPTZ nullable), `replaced_by_id` (UUID nullable FK -> `refresh_tokens.id`), `ip_address` (VARCHAR(45)), `user_agent` (VARCHAR(512)), `created_at` (TIMESTAMPTZ).
- **Indexes**: `UNIQUE (token_hash)`, `INDEX (user_id, revoked_at)`, `INDEX (family_id)`.

### 3.2 `interview_assignments`
Maps interviewers and secondary recruiters to specific interviews for fine-grained RBAC scoping.
- **Columns**: `id` (UUID PK), `interview_id` (FK -> `interviews.id` `ON DELETE CASCADE`), `user_id` (FK -> `users.id` `ON DELETE CASCADE`), `assignment_role` (`VARCHAR(32)` `CHECK (assignment_role IN ('lead_interviewer','panelist','reviewer'))`), `assigned_by` (FK -> `users.id` `ON DELETE SET NULL`), `created_at` (TIMESTAMPTZ).
- **Constraints**: `UNIQUE (interview_id, user_id)`.

### 3.3 `audit_logs`
Append-only security and compliance audit trail.
- **Columns**: `id` (UUID PK), `actor_id` (FK -> `users.id` `ON DELETE SET NULL`, nullable), `actor_role` (VARCHAR(32)), `action` (VARCHAR(64) e.g., `auth.login.success`, `interview.delete`, `report.export`, `user.role_change`), `resource_type` (VARCHAR(48)), `resource_id` (UUID nullable), `status` (`VARCHAR(16)` `CHECK (status IN ('success','denied','failure'))`), `ip_address` (VARCHAR(45)), `request_id` (VARCHAR(64)), `details_json` (JSONB), `created_at` (TIMESTAMPTZ).
- **Indexes**: `INDEX (actor_id, created_at DESC)`, `INDEX (resource_type, resource_id)`, `INDEX (action, created_at DESC)`.

### 3.4 `outbox_events`
Implements the **Transactional Outbox** pattern with lease-based claims (`0001_initial_schema` + `0002_phase4_tasks_leases`) so domain writes and Celery broker dispatches are atomic and crash-safe.
- **Columns**: `id` (UUID PK), `aggregate_type` (VARCHAR(48)), `aggregate_id` (UUID), `event_type` (VARCHAR(64)), `queue_name` (VARCHAR(32)), `payload_json` (JSONB), `status` (`VARCHAR(24)` `CHECK (status IN ('pending','claimed','dispatched','failed'))`), `claimed_by` (VARCHAR(128) nullable), `claimed_at` (TIMESTAMPTZ nullable), `claim_expires_at` (TIMESTAMPTZ nullable), `retry_count` (INTEGER default 0), `last_error` (TEXT nullable), `available_at` (TIMESTAMPTZ default `now()`), `processed_at` (TIMESTAMPTZ nullable), `created_at` (TIMESTAMPTZ default `now()`).
- **Indexes**: Partial index `ix_outbox_events_pending (available_at, created_at) WHERE status = 'pending'`, partial index `ix_outbox_events_claimed_expires (claim_expires_at) WHERE status = 'claimed'`.

---

## 4. Migration & Retention Rules

1. **Alembic Discipline**: Schema changes occur exclusively via Alembic migrations in `backend/app/migrations/versions/`.
2. **Legacy Data Backfill**: Optional one-time CLI script (`scripts/import_legacy_sessions.py`) can import existing `outputs/*.json` and `uploads/*` into PostgreSQL + S3 under a designated migration admin user.
3. **Soft Delete & GDPR Purge**: `interviews.deleted_at` hides records immediately from queries while a Celery `s3_purge` task deletes S3 objects asynchronously and removes/anonymizes PII after retention window.
