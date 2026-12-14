# 05 — API Contracts

> **Compatibility Guarantee**: All **8 existing API operations** observed in `C:\Coding\hackathon\new\pseudo-iras\interview-intelligence` (plus root `GET /`) are preserved via backward-compatible adapter routes under `/api/*`, while the upgraded platform standardizes on **23 versioned operations** under `/api/v1/*`.  
> **Approved Auth Policy (Decision 2)**: All 8 legacy `/api/*` business operations **must require Bearer JWT authentication** once Phase 4 is implemented, **including in development**.

---

## 1. Existing vs. Target API Mapping

### 1.1 Existing 8 API Operations (Inspected Baseline)

| # | Existing Method & Path | Existing Handler | Current Behavior | Preserved Target Mapping |
|---|---|---|---|---|
| 1 | `POST /api/upload/` | `routes/upload.py:upload_interview` | Saves file to local `backend/uploads/{session_id}{ext}`, returns `UploadResponse` | Mapped to **Op #10** (`POST /api/v1/interviews/upload`); streams to S3 + creates `interviews` row |
| 2 | `POST /api/analyze/` | `routes/analyze.py:analyze_interview` | **Sync blocking** full pipeline (currently broken by `analyzer.py` defect) | Mapped to **Op #11** (`POST /api/v1/interviews/{session_id}/analyze`); enqueues Celery job (`202` in v1, optional `?sync=false` / `202` compat) |
| 3 | `GET /api/dashboard/` | `routes/dashboard.py:list_all_sessions` | Scans `backend/outputs/*.json`, returns `sessions` + `count` | Mapped to **Op #12** (`GET /api/v1/interviews`); paginated RBAC-filtered PostgreSQL query |
| 4 | `GET /api/dashboard/{session_id}` | `routes/dashboard.py:get_report` | Reads `outputs/{session_id}.json`, formats without raw transcript | Mapped to **Op #13** (`GET /api/v1/interviews/{session_id}`); queries `reports` + `metrics` |
| 5 | `DELETE /api/dashboard/{session_id}` | `routes/dashboard.py:delete_session` | Removes upload + report JSON from disk | Mapped to **Op #14** (`DELETE /api/v1/interviews/{session_id}`); soft-delete + S3 purge task |
| 6 | `POST /api/email/send` | `routes/email.py:email_report` | Sends HTML email synchronously (or mock fallback) | Mapped to **Op #20** (`POST /api/v1/email/send`); enqueues Celery `notifications` task |
| 7 | `POST /api/resume/upload-and-match` | `routes/resume.py:upload_and_match_resume` | Parses PDF/DOCX/TXT, calls Gemini ATS match | Mapped to **Op #21** (`POST /api/v1/resumes/upload-and-match`); stores in S3 + `resumes` table |
| 8 | `POST /api/resume/match-with-session` | `routes/resume.py:match_resume_with_interview` | Parses resume, loads session transcript, calls Gemini | Mapped to **Op #22** (`POST /api/v1/resumes/match-with-session`); reads DB transcript + stores `resumes` row |

*(Note: `GET /` root health message in `main.py` is also preserved and supplemented by **Op #1** `GET /api/v1/health`.)*

---

## 2. Standard Error Envelope & Status Codes

All `/api/v1/*` error responses use a unified JSON envelope:

```json
{
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "Interview session 898030f7-5590-46c9-8894-a73dd8c41bc9 was not found.",
    "details": null,
    "request_id": "req_01J...",
    "timestamp": "2026-12-11T00:25:00Z"
  }
}
```

| Status | Meaning | Common Error Codes |
|---|---|---|
| `400` | Bad Request / Unsupported Media | `INVALID_FILE_TYPE`, `FILE_TOO_LARGE`, `INVALID_STATE_TRANSITION` |
| `401` | Unauthenticated | `TOKEN_MISSING`, `TOKEN_EXPIRED`, `TOKEN_INVALID`, `INVALID_CREDENTIALS` |
| `403` | Forbidden | `INSUFFICIENT_ROLE`, `RESOURCE_ACCESS_DENIED`, `ACCOUNT_INACTIVE` |
| `404` | Not Found | `INTERVIEW_NOT_FOUND`, `REPORT_NOT_FOUND`, `TASK_NOT_FOUND`, `USER_NOT_FOUND` |
| `409` | Conflict | `EMAIL_ALREADY_EXISTS`, `ANALYSIS_ALREADY_IN_PROGRESS` |
| `422` | Validation Error | `VALIDATION_ERROR` (Pydantic field errors in `details`) |
| `429` | Rate Limit Exceeded | `RATE_LIMIT_EXCEEDED` (includes `Retry-After` header) |
| `502` / `503` | Upstream / Dependency Unavailable | `AI_PROVIDER_ERROR`, `STORAGE_UNAVAILABLE`, `DEPENDENCY_UNHEALTHY` |

---

## 3. Target 23 API Operations Specification

### Summary Matrix

| # | Method & Endpoint | Group | Status | Auth | Allowed Roles | Success Code |
|---|---|---|---|---|---|---|
| 1 | `GET /api/v1/health` | System | Target | Public | All | `200` / `503` |
| 2 | `POST /api/v1/auth/register` | Auth | Target | Public | All | `201` |
| 3 | `POST /api/v1/auth/login` | Auth | Target | Public | All | `200` |
| 4 | `POST /api/v1/auth/refresh` | Auth | Target | Refresh Cookie/Body | Authenticated | `200` |
| 5 | `POST /api/v1/auth/logout` | Auth | Target | Bearer JWT | Authenticated | `204` |
| 6 | `GET /api/v1/auth/me` | Auth | Target | Bearer JWT | Any Active User | `200` |
| 7 | `GET /api/v1/users` | Users | Target | Bearer JWT | `admin` | `200` |
| 8 | `PATCH /api/v1/users/{user_id}` | Users | Target | Bearer JWT | `admin` | `200` |
| 9 | `POST /api/v1/interviews/presign` | Interviews | Target | Bearer JWT | `admin`, `recruiter`, `interviewer`, `candidate` | `201` |
| 10 | `POST /api/v1/interviews/upload` | Interviews | Preserved (#1) | Bearer JWT | `admin`, `recruiter`, `interviewer`, `candidate` | `201` |
| 11 | `POST /api/v1/interviews/{session_id}/analyze` | Interviews | Preserved (#2) | Bearer JWT | `admin`, `recruiter`, `interviewer` (assigned/owner) | `202` |
| 12 | `GET /api/v1/interviews` | Interviews | Preserved (#3) | Bearer JWT | All (scoped by role/assignment) | `200` |
| 13 | `GET /api/v1/interviews/{session_id}` | Interviews | Preserved (#4) | Bearer JWT | All (scoped by role/assignment) | `200` |
| 14 | `DELETE /api/v1/interviews/{session_id}` | Interviews | Preserved (#5) | Bearer JWT | `admin`, `recruiter` (owner) | `200` |
| 15 | `GET /api/v1/interviews/{session_id}/transcript` | Interviews | Target | Bearer JWT | `admin`, `recruiter`, `interviewer` (assigned) | `200` |
| 16 | `GET /api/v1/interviews/{session_id}/export` | Interviews | Target | Bearer JWT | `admin`, `recruiter`, `interviewer` (assigned) | `200` |
| 17 | `POST /api/v1/interviews/{session_id}/assignments` | Interviews | Target | Bearer JWT | `admin`, `recruiter` (owner) | `201` |
| 18 | `GET /api/v1/tasks/{task_id}` | Tasks | Target | Bearer JWT | Owner / Assigned / `admin` | `200` |
| 19 | `POST /api/v1/tasks/{task_id}/retry` | Tasks | Target | Bearer JWT | `admin`, `recruiter`, `interviewer` (owner) | `202` |
| 20 | `POST /api/v1/email/send` | Email | Preserved (#6) | Bearer JWT | `admin`, `recruiter`, `interviewer` | `202` |
| 21 | `POST /api/v1/resumes/upload-and-match` | Resumes | Preserved (#7) | Bearer JWT | `admin`, `recruiter`, `interviewer`, `candidate` | `200` / `202` |
| 22 | `POST /api/v1/resumes/match-with-session` | Resumes | Preserved (#8) | Bearer JWT | `admin`, `recruiter`, `interviewer` | `200` / `202` |
| 23 | `GET /api/v1/audit-logs` | Audit | Target | Bearer JWT | `admin` | `200` |

---

### Detailed Endpoint Contracts

#### Op #1 — `GET /api/v1/health`
- **Auth**: None (Public).
- **Response (`200 OK` / `503 Service Unavailable`)**:
```json
{
  "status": "healthy",
  "version": "2.0.0",
  "checks": { "postgres": "ok", "redis": "ok", "s3": "ok" }
}
```

#### Op #2 — `POST /api/v1/auth/register`
- **Auth**: Public (self-registration creates `candidate` by default; elevated roles require admin or invite token).
- **Request**: `{ "email": "string", "password": "string (min 12 chars)", "full_name": "string" }`
- **Response (`201 Created`)**: `{ "id": "uuid", "email": "string", "full_name": "string", "role": "candidate", "is_active": true }`
- **Errors**: `409 EMAIL_ALREADY_EXISTS`, `422 VALIDATION_ERROR`.

#### Op #3 — `POST /api/v1/auth/login`
- **Auth**: Public (Rate-limited: 5 req/min per IP+email).
- **Request**: `{ "email": "string", "password": "string" }`
- **Response (`200 OK`)**: `{ "access_token": "jwt", "token_type": "bearer", "expires_in": 900, "user": { "id": "uuid", "email": "string", "role": "string" } }` + `Set-Cookie: refresh_token=...; HttpOnly; Secure; SameSite=Lax`.
- **Errors**: `401 INVALID_CREDENTIALS`, `403 ACCOUNT_INACTIVE`, `429 RATE_LIMIT_EXCEEDED`.

#### Op #4 — `POST /api/v1/auth/refresh`
- **Auth**: Valid opaque `refresh_token` (cookie or JSON body for non-browser clients).
- **Response (`200 OK`)**: `{ "access_token": "jwt", "token_type": "bearer", "expires_in": 900 }` + rotated `Set-Cookie`.
- **Errors**: `401 TOKEN_INVALID` (triggers family revocation on reuse), `401 TOKEN_EXPIRED`.

#### Op #5 — `POST /api/v1/auth/logout`
- **Auth**: Bearer JWT + optional `refresh_token` cookie.
- **Response (`204 No Content`)**: Revokes refresh token family and adds access `jti` to Redis denylist.

#### Op #6 — `GET /api/v1/auth/me`
- **Auth**: Bearer JWT.
- **Response (`200 OK`)**: `{ "id": "uuid", "email": "string", "full_name": "string", "role": "string", "is_active": true, "created_at": "iso8601" }`.

#### Op #7 — `GET /api/v1/users`
- **Auth/RBAC**: Bearer JWT; `admin` only.
- **Query**: `page`, `page_size`, `role`, `is_active`, `search`.
- **Response (`200 OK`)**: `{ "items": [...], "total": 42, "page": 1, "page_size": 20 }`.

#### Op #8 — `PATCH /api/v1/users/{user_id}`
- **Auth/RBAC**: Bearer JWT; `admin` only.
- **Request**: `{ "role": "recruiter", "is_active": true }`
- **Response (`200 OK`)**: Updated user object; writes `audit_logs` entry.
- **Errors**: `404 USER_NOT_FOUND`, `400 CANNOT_DEMOTE_SELF`.

#### Op #9 — `POST /api/v1/interviews/presign`
- **Auth/RBAC**: Bearer JWT; all active roles.
- **Request**: `{ "filename": "interview.mp4", "content_type": "video/mp4", "file_size_bytes": 52428800, "candidate_name": "Jane Doe", "candidate_email": "jane@example.com", "job_role": "Backend Engineer", "experience_level": "senior" }`
- **Response (`201 Created`)**: `{ "session_id": "uuid", "interview_id": "uuid", "upload_url": "https://s3...", "upload_headers": {"Content-Type": "video/mp4"}, "s3_key": "interviews/...", "expires_in": 900 }`.
- **Errors**: `400 INVALID_FILE_TYPE`, `400 FILE_TOO_LARGE`.

#### Op #10 — `POST /api/v1/interviews/upload` *(Preserves `POST /api/upload/`)*
- **Auth/RBAC**: Bearer JWT; all active roles.
- **Request (`multipart/form-data`)**: `file` (audio/video), optional `job_role`, `experience_level`, `candidate_name`, `candidate_email` — OR JSON completion confirm `{ "session_id": "uuid" }` after presigned S3 upload.
- **Response (`201 Created` / `200` on legacy `/api/upload/`)**: `{ "session_id": "uuid", "filename": "string", "file_path": "s3://...", "message": "File uploaded successfully. Use session_id to trigger analysis." }`.

#### Op #11 — `POST /api/v1/interviews/{session_id}/analyze` *(Preserves `POST /api/analyze/`)*
- **Auth/RBAC**: Bearer JWT; `admin` or assigned `interviewer`.
- **Request**: `{ "job_role": "Software Engineer", "experience_level": "mid", "idempotency_key": "optional-string" }`
- **Response (`202 Accepted`)**: `{ "task_id": "uuid", "session_id": "uuid", "status": "queued", "progress": 0, "message": "Analysis queued. Poll /api/v1/tasks/{task_id}." }`.
- **Errors**: `400 MEDIA_NOT_UPLOADED`, `403 RESOURCE_ACCESS_DENIED`, `404 INTERVIEW_NOT_FOUND`, `409 ANALYSIS_ALREADY_IN_PROGRESS` / `IDEMPOTENCY_KEY_CONFLICT`.

#### Op #12 — `GET /api/v1/interviews` *(Preserves `GET /api/dashboard/`)*
- **Auth/RBAC**: Bearer JWT; `admin`/`recruiter` see org/owned interviews, `interviewer` sees assigned interviews, `candidate` sees own interviews.
- **Query**: `page`, `page_size`, `status`, `job_role`, `min_score`, `search`.
- **Response (`200 OK`)**: `{ "sessions": [...], "count": 10, "page": 1, "page_size": 20, "total": 10 }`.

#### Op #13 — `GET /api/v1/interviews/{session_id}` *(Preserves `GET /api/dashboard/{session_id}`)*
- **Auth/RBAC**: Bearer JWT + resource access check (`admin`, owner, assigned `interviewer`, or `candidate` if released).
- **Response (`200 OK`)**: Preserves `ReportResponse` shape `{ "session_id": "uuid", "report": { "session_id", "generated_at", "job_role", "overall_score", "summary", "scores", "strengths", "weaknesses", "tips", "audio", "emotion_profile" } }` (and returns structured interview detail metadata under `/api/v1/interviews/{session_id}` with authorized media retrieval via `GET /api/v1/interviews/{session_id}/media`).
- **Errors**: `403 RESOURCE_ACCESS_DENIED`, `404 REPORT_NOT_FOUND`.

#### Op #14 — `DELETE /api/v1/interviews/{session_id}` *(Preserves `DELETE /api/dashboard/{session_id}`)*
- **Auth/RBAC**: Bearer JWT; `admin` or owning `recruiter`.
- **Response (`200 OK`)**: `{ "message": "Session {session_id} deleted successfully.", "purge_task_id": "uuid" }`.

#### Op #15 — `GET /api/v1/interviews/{session_id}/transcript` *(Phase 5 Implemented)*
- **Auth/RBAC**: Bearer JWT; `admin` or assigned `interviewer` (`403 RESOURCE_ACCESS_DENIED` audited for candidates or unassigned interviewers).
- **Response (`200 OK`)**: `{ "session_id": "uuid", "interview_id": "uuid", "language": "en", "provider": "groq", "model_name": "whisper-large-v3", "word_count": 397, "duration_seconds": 142.5, "is_silent": false, "full_text": "...", "segments": [{"start": 0.0, "end": 4.2, "text": "..."}], "created_at": "iso8601" }`.

#### Op #16 — `GET /api/v1/interviews/{session_id}/export` *(Phase 5 Implemented)*
- **Auth/RBAC**: Bearer JWT; `admin` or assigned `interviewer`.
- **Query**: `format=json|pdf`.
- **Response (`200 OK`)**: For `format=json`, returns canonical sanitized JSON report (`requires_human_review: true`, `advisory_notice`, `model_metadata`, `supporting_evidence`, `assessment_limitations`); for `format=pdf`, returns short-lived presigned S3 GET URL `{ "session_id", "report_id", "version", "format": "pdf", "filename", "download_url", "expires_in" }`; writes `audit_logs` (`interview.report.exported`).

#### Op #16A — `POST /api/v1/interviews/{session_id}/release` *(Phase 5.1 Implemented)*
- **Auth/RBAC**: Bearer JWT; `admin` or assigned `interviewer` (`403` for candidates or unassigned interviewers).
- **Preconditions**: Interview `status == "completed"` and persisted `Report` exists (`409 INTERVIEW_NOT_COMPLETED` / `404 REPORT_NOT_FOUND`).
- **Response (`200 OK`)**: Idempotently transitions `release_status` to `"released"`, persists explicitly allowlisted `candidate_feedback_json`, and writes `audit_logs` (`interview.report.released`).

#### Op #16B — `POST /api/v1/interviews/{session_id}/revoke-release` *(Phase 5.1 Implemented)*
- **Auth/RBAC**: Bearer JWT; `admin` or assigned `interviewer`.
- **Response (`200 OK`)**: Transitions `release_status` to `"revoked"`, clears `candidate_feedback_json`, immediately blocks subsequent candidate reads, notes previously downloaded copies cannot be recalled, and writes `audit_logs` (`interview.report.release_revoked`).

#### Op #17 — `POST /api/v1/interviews/{session_id}/assignments`
- **Auth/RBAC**: Bearer JWT; `admin` or owning `recruiter`.
- **Request**: `{ "user_id": "uuid", "assignment_role": "lead_interviewer|panelist|reviewer" }`
- **Response (`201 Created`)**: `{ "id": "uuid", "interview_id": "uuid", "user_id": "uuid", "assignment_role": "panelist" }`.

#### Op #18 — `GET /api/v1/tasks/{task_id}`
- **Auth/RBAC**: Bearer JWT; task creator, authorized interview viewer, or `admin`.
- **Response (`200 OK`)**: `{ "task_id": "uuid", "interview_id": "uuid", "session_id": "uuid", "task_type": "interview_analysis", "status": "processing", "current_stage": "ai_scoring", "progress": 75, "progress_pct": 75, "attempt_count": 1, "max_attempts": 3, "error_message": null, "started_at": "iso8601", "completed_at": null, "created_at": "iso8601", "updated_at": "iso8601" }`.

#### Op #19 — `POST /api/v1/tasks/{task_id}/retry`
- **Auth/RBAC**: Bearer JWT; `admin` or authorized `interviewer`.
- **Response (`202 Accepted`)**: `{ "task_id": "uuid", "session_id": "uuid", "status": "queued", "progress": 0, "attempt_count": 0, "message": "Task {task_id} re-queued for execution." }`.
- **Errors**: `400 INVALID_STATE_TRANSITION` (only `failed` or `dead_lettered` tasks can be retried), `400 INTERVIEW_DELETED`, `409 ANALYSIS_ALREADY_IN_PROGRESS`.

#### Op #20 — `POST /api/v1/email/send` *(Phase 6 Implemented; Preserves `POST /api/email/send`)*
- **Auth/RBAC**: Bearer JWT; `admin` or explicitly assigned `interviewer` (`403` for candidates or unassigned interviewers).
- **Preconditions**: Latest `Report` must exist (`404 REPORT_NOT_FOUND`), must be actively released (`release_status == "released"` with valid `candidate_feedback_json`, else `409 REPORT_NOT_RELEASED`), `to_email` must match the recorded `interview.candidate_email` or linked `candidate_id` user email (`403 RECIPIENT_NOT_AUTHORIZED`), and no active `email_report` task may already be queued/processing (`409 EMAIL_ALREADY_IN_PROGRESS` unless same `idempotency_key`).
- **Request**: `{ "session_id": "uuid", "to_email": "candidate@example.com", "candidate_name": "Candidate", "idempotency_key": "optional-string" }`
- **Response (`202 Accepted`)**: `{ "success": true, "task_id": "uuid", "session_id": "uuid", "status": "queued", "message": "Email delivery queued for candidate@example.com" }`.

#### Op #21 — `POST /api/v1/resumes/upload-and-match` *(Phase 6 Implemented; Preserves `POST /api/resume/upload-and-match`)*
- **Auth/RBAC**: Bearer JWT; all active roles.
- **Request (`multipart/form-data`)**: `file` (`.pdf`, `.docx`, `.txt`, max 10 MiB, magic-byte & OOXML archive validated), `job_role`, `job_description`.
- **Response (`200 OK`)**: `{ "resume_id": "uuid", "job_role": "string", "match_score": 82.5, "matched_skills": [...], "missing_skills": [...], "recommendations": [...], "experience_fit": "strong", "summary": "string", "s3_key": "resumes/...", "original_filename": "cv.pdf", "created_at": "iso8601" }`.

#### Op #22 — `POST /api/v1/resumes/match-with-session` *(Phase 6 Implemented; Preserves `POST /api/resume/match-with-session`)*
- **Auth/RBAC**: Bearer JWT; `admin` or assigned `interviewer` (`403` for candidates or unassigned interviewers); requires completed session transcript (`409 TRANSCRIPT_NOT_READY` if absent).
- **Request (`multipart/form-data`)**: `resume_file` (`.pdf`, `.docx`, `.txt`, max 10 MiB), `session_id`, `job_role` (optional override).
- **Response (`200 OK`)**: `{ "session_id": "uuid", "resume_id": "uuid", "job_role": "string", "resume_interview_alignment": { "alignment_score": 82.0, "strengths_confirmed": [...], "gaps_or_discrepancies": [...], "follow_up_questions": [...], ... }, "s3_key": "resumes/...", "created_at": "iso8601" }`.

#### Op #23 — `GET /api/v1/audit-logs`
- **Auth/RBAC**: Bearer JWT; `admin` only.
- **Query**: `actor_id`, `action`, `resource_type`, `from`, `to`, `page`, `page_size`.
- **Response (`200 OK`)**: Paginated list of immutable audit records.
