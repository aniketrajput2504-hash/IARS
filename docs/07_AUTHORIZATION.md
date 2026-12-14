# 07 — Authorization Design (RBAC & Resource Scoping)

> **Current Prototype State**: **None**. Any caller can list, read, email, or delete any `session_id`.  
> **Phase 2 Implementation State**: Role-Based Access Control (**RBAC**) implemented for the three active Phase 2 roles (`admin`, `interviewer`, `candidate`) with resource ownership and `interview_assignments` checks (`recruiter` remains reserved in the Phase 0 schema check constraint for future expansion if needed).

---

## 1. Role Definitions

| Role | Intended Persona | Scope Summary |
|---|---|---|
| **`admin`** | Platform / Security Administrator | Full system access: manage users/roles, inspect audit logs, access/delete any interview, retry any task. |
| **`recruiter`** | Talent Acquisition / Hiring Manager | Create/upload interviews, assign interviewers, trigger analysis, view/export reports, match resumes, send candidate emails, delete own interviews. |
| **`interviewer`** | Technical / Behavioral Panelist | View interviews and transcripts **only for interviews assigned via `interview_assignments`**, trigger analysis/email on assigned interviews, run resume-session alignment. |
| **`candidate`** | Job Applicant | Upload own interview/resume, view own interview status and **released** summary report (raw internal notes/other candidates strictly isolated). |

---

## 2. RBAC Permission Matrix

| Operation | `admin` | `recruiter` | `interviewer` | `candidate` |
|---|---|---|---|---|
| `GET /api/v1/auth/me` | Yes | Yes | Yes | Yes |
| `GET /api/v1/users`, `PATCH /api/v1/users/{id}` | Yes | No | No | No |
| `GET /api/v1/audit-logs` | Yes | No | No | No |
| `POST /api/v1/interviews/presign` & `/upload` | Yes | Yes | Yes (own) | Yes (own) |
| `POST /api/v1/interviews/{id}/analyze` | Yes | Yes (owner) | Yes (assigned) | No |
| `GET /api/v1/interviews` | All | Owned / Org | Assigned only | Own only |
| `GET /api/v1/interviews/{id}` (Report) | Yes | Yes (owner) | Yes (assigned) | Own only |
| `GET /api/v1/interviews/{id}/transcript` | Yes | Yes (owner) | Yes (assigned) | No (unless enabled) |
| `GET /api/v1/interviews/{id}/export` | Yes | Yes (owner) | Yes (assigned) | No |
| `DELETE /api/v1/interviews/{id}` | Yes | Yes (owner) | No | No |
| `POST /api/v1/interviews/{id}/assignments` | Yes | Yes (owner) | No | No |
| `GET /api/v1/tasks/{task_id}` | Yes | Yes (owner) | Yes (assigned) | Yes (own) |
| `POST /api/v1/tasks/{task_id}/retry` | Yes | Yes (owner) | Yes (assigned) | No |
| `POST /api/v1/email/send` | Yes | Yes (owner) | Yes (assigned) | No |
| `POST /api/v1/resumes/upload-and-match` | Yes | Yes | Yes | Yes (own) |
| `POST /api/v1/resumes/match-with-session` | Yes | Yes (owner) | Yes (assigned) | No |

---

## 3. Authorization Workflow Diagram

```mermaid
flowchart TD
    Req["Incoming HTTP Request"] --> HasJWT{"Valid Bearer JWT & Active User?"}
    HasJWT -- "No" --> E401["401 Unauthorized (TOKEN_MISSING / INVALID)"]
    HasJWT -- "Yes" --> RoleCheck{"Role permitted for endpoint?"}
    RoleCheck -- "No" --> AuditDeny1["Write audit_logs (status=denied)"]
    AuditDeny1 --> E403Role["403 Forbidden (INSUFFICIENT_ROLE)"]
    RoleCheck -- "Yes" --> IsResourceScoped{"Endpoint targets specific resource?"}
    IsResourceScoped -- "No (e.g. list / create)" --> ScopeQuery["Apply SQL scope filter by role & user_id"]
    ScopeQuery --> Allow["Execute Service Handler (2xx)"]
    IsResourceScoped -- "Yes (e.g. session_id)" --> Exists{"Resource exists & not deleted?"}
    Exists -- "No" --> E404["404 Not Found"]
    Exists -- "Yes" --> IsAdmin{"Actor role == admin?"}
    IsAdmin -- "Yes" --> Allow
    IsAdmin -- "No" --> OwnershipCheck{"Owner, Candidate match, or in interview_assignments?"}
    OwnershipCheck -- "Yes" --> Allow
    OwnershipCheck -- "No" --> AuditDeny2["Write audit_logs (status=denied)"]
    AuditDeny2 --> E403Res["403 Forbidden (RESOURCE_ACCESS_DENIED)"]
```

---

- **Candidate Report Visibility (`Decision 2` & `0003` Migration Implemented)**:
  - `GET /api/v1/interviews/{session_id}` and `GET /api/dashboard/{session_id}` use strict allowlisted schemas (`CandidateInterviewDetailResponse`, `CandidateReleasedFeedbackSchema`, `CandidateDashboardDetailResponse`) when the caller is `candidate`.
  - Reports default to `release_status = "pending"` (`0003_report_candidate_release.py` adds `release_status`, `released_at`, `released_by`, `candidate_feedback_json`, `revoked_at`, `revoked_by` on `reports`). Unreleased/revoked reports fail closed (`report_released: false, candidate_feedback: null`).
  - Only `admin` or assigned `interviewer` may call `POST /api/v1/interviews/{session_id}/release` and `POST /api/v1/interviews/{session_id}/revoke-release` (idempotent & concurrency-safe). Regenerated report versions reset `release_status` to `"pending"`. Note: revoking release immediately blocks subsequent candidate API reads, while previously downloaded copies cannot be recalled.
- **Interviewer Auto-Assignment (`Decision 3` Implemented)**:
  - When an `interviewer` uploads an interview (`POST /api/v1/interviews/presign`, `/upload`, `/api/upload/`), valid `candidate_name`, `candidate_email`, and explicit `candidate_consent=true` are enforced server-side, a matching active `candidate` account is linked by email, and an `InterviewAssignment(assignment_role="lead_interviewer")` + `interview.assignment.auto_created` audit entry are committed in the same transaction. Interviewers cannot assign themselves to existing interviews (`403`).
- **Administrator & Interviewer Transcript/Export Auditing (`Decision 4` Implemented)**:
  - `GET /api/v1/interviews/{session_id}/transcript` requires explicit assignment (`interviewer`) OR explicit documented `access_reason` (`?reason=` or `X-Access-Reason`, `>= 5` chars) for `admin` break-glass reads (`403 EXPLICIT_ACCESS_REASON_REQUIRED` if missing).
  - Every granted or denied transcript read (`interview.transcript.viewed`) and report export (`interview.report.exported`) records `actor_id`, `actor_role`, `resource_type`, `session_id`, `request_id`, UTC `created_at`, `outcome`, and `access_reason` without logging transcript text, tokens, or credentials.

---

## 4. Enforcement Implementation Pattern

1. **FastAPI Dependency Injection**:
   - `get_current_active_user`: Validates JWT signature, `exp`, Redis JTI denylist, and `user.is_active`.
   - `require_roles(*allowed_roles)`: Declarative dependency attached to router endpoints for coarse role verification.
   - `InterviewAccessChecker(permission="read|analyze|manage")`: Service/dependency verifying `interviews.owner_id == user.id`, `interviews.candidate_id == user.id` (for candidate read), or `EXISTS (SELECT 1 FROM interview_assignments WHERE interview_id = ... AND user_id = ...)`.
2. **Legacy `/api/*` Adapter Security (Mandatory JWT)**:
   - Once Phase 4 is implemented, all 8 legacy `/api/*` business operations **must require Bearer JWT authentication** and RBAC checks **in all environments, including development**, to prevent bypassing security through unversioned routes.
3. **Fail-Closed Default**:
   - Any newly added route without explicit public allowlisting rejects unauthenticated requests by default.
