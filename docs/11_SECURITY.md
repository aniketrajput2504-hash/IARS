# 11 — Security Architecture & Hardening

> **Baseline Risk Summary**: The inspected prototype has no authentication, no RBAC, `allow_origins=["*"]` with `allow_credentials=True`, unbounded `await file.read()`, no magic-byte file verification, missing extension validation on `/api/resume/match-with-session`, raw transcript prompt injection exposure, and `print()` statements risking PII/secret leakage.

---

## 1. Threat Model & Mitigations (STRIDE)

| Threat Category | Concrete Risk in IARS | Target Mitigation |
|---|---|---|
| **Spoofing** | Stolen JWT or credential stuffing on `/login` | Argon2id hashing, Redis rate limiting (5 req/min/IP+email), short 15-min JWT TTL, rotated refresh tokens with reuse detection |
| **Tampering** | Malicious file disguised as `.mp4` or `.pdf`; prompt injection inside interview transcript | Magic-byte + `ffprobe` validation before processing; untrusted-data XML/delimiter wrapping + strict Pydantic JSON schema in Gemini prompts |
| **Repudiation** | Unrecorded deletions, role changes, or report exports | Append-only `audit_logs` table capturing `actor_id`, `action`, `resource_id`, `ip_address`, `request_id` |
| **Information Disclosure** | Unauthorized access to candidate audio/transcripts/resumes; `.env` or PII in logs | Strict RBAC + `interview_assignments` scoping; private S3 bucket with 5-min presigned GET URLs; log redaction (using `mask_email`, zero token/body logging) |
| **Denial of Service** | Huge multipart uploads exhausting RAM; expensive AI calls triggered repeatedly | Direct S3 presigned uploads (`500 MB` policy cap), streaming legacy proxy, Redis token-bucket rate limits, analysis idempotency locks |
| **Elevation of Privilege** | Candidate modifying role or viewing other candidates' reports | Server-side `require_roles` + `InterviewAccessChecker`; `role` fixed to `candidate` on self-registration |

---

## 2. Transport, Headers & CORS Hardening

1. **CORS Policy** *(fixes prototype `allow_origins=["*"]` + `allow_credentials=True` spec conflict)*:
   - Explicit allowlist from `CORS_ALLOWED_ORIGINS` (e.g., `https://app.iars.example.com`, `http://localhost:5173` in dev).
   - `allow_credentials=True` only for allowlisted origins; explicit methods (`GET, POST, PATCH, DELETE, OPTIONS`) and headers (`Authorization, Content-Type, X-Request-ID`).
2. **Nginx / API Security Headers**:
   - `Strict-Transport-Security: max-age=31536000; includeSubDomains`
   - `X-Content-Type-Options: nosniff`
   - `X-Frame-Options: DENY`
   - `Referrer-Policy: strict-origin-when-cross-origin`
   - `Content-Security-Policy` restricting script/connect sources to self, S3 presigned domain, and API origin.

---

## 3. Rate Limiting (Redis Sliding Window)

| Scope | Limit | Purpose |
|---|---|---|
| `POST /api/v1/auth/login`, `/register` | `5 req / min` per IP & email | Brute-force & account enumeration defense |
| `POST /api/v1/interviews/{id}/analyze` | `10 req / hour` per user | Prevent AI API cost abuse |
| `POST /api/v1/resumes/*`, `/email/send` | `20 req / hour` per user | Prevent LLM & SMTP spam |
| General authenticated read APIs | `120 req / min` per user | Fair usage & burst protection |

---

## 4. Secrets & Dependency Management

- **Zero Secrets in Git**: `.gitignore` excludes `.env`, `*.pem`, `*.key`, `uploads/`, `outputs/`.
- **Production Secret Store**: AWS Secrets Manager injects `DATABASE_URL`, `REDIS_URL`, `JWT_PRIVATE_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `SMTP_PASSWORD` into ECS task definitions at runtime.
- **Supply Chain Security**: `pip-audit` / `npm audit` and Trivy container image scanning run in GitHub Actions CI before merging or pushing images.
- **PII Protection**:
  - `email_service.py` mock mode disabled in production (`ENVIRONMENT=production` fails fast if SES/SMTP is misconfigured).
  - Transcripts and resume texts are excluded from application logs and Prometheus labels.
- **Upload & Object Storage Hardening (Phase 3 Implemented)**:
  - Server-controlled partitioned `s3_key` generation; filenames containing `/`, `\`, `..`, or null bytes are rejected (`INVALID_FILENAME`).
  - Extension allowlist, MIME type validation, size limits (`MAX_INTERVIEW_UPLOAD_BYTES`), and container magic-byte inspection (`validate_magic_bytes`) reject disguised binaries/PDFs and clean up invalid S3 objects immediately.
- **Async Task & Worker Hardening (Phase 4 Implemented)**:
  - Task polling (`GET /api/v1/tasks/{task_id}`) and retries (`POST /api/v1/tasks/{task_id}/retry`) enforce `InterviewAccessChecker` and role guards (`403 RESOURCE_ACCESS_DENIED` audited).
  - Error messages persisted in `tasks.error_message` and `outbox_events.last_error` pass through `sanitize_error_message()` to strip embedded URL credentials and cap length.
  - Worker temporary cleanup (`cleanup_worker_temp_files_job`) resolves paths and restricts deletion strictly to `job_*` directories inside `WORKER_TEMP_DIR`.
