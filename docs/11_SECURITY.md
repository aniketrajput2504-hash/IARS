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
- **AI Pipeline & Export Hardening (Phase 5 Implemented)**:
  - **Content-First Media Validation**: `MediaProcessorService.validate_and_probe` checks magic bytes + `ffprobe` audio streams (`shell=False`, strict timeouts, size & duration caps) rather than trusting filenames or MIME headers.
  - **Prompt Injection & Secret Defense**: Untrusted interview transcripts are bounded (`GEMINI_MAX_INPUT_CHARS`), sanitized, and isolated inside `<UNTRUSTED_INTERVIEW_TRANSCRIPT>` XML fences; tag-breakout sequences are neutralized, API keys/credentials never enter prompts or structured logs, and complete transcripts are omitted from log output.
  - **Bias & Suitability Safeguard**: Emotion detection is disabled by default (`ENABLE_EMOTION_DETECTION=false`); emotion, accent, and personality inference are excluded from suitability scoring, and every AI report marks `requires_human_review=true` with an advisory disclaimer.
  - **Safe PDF Rendering & Private Export Access**: `generate_report_pdf_bytes` escapes all dynamic values via `xml.sax.saxutils.escape` before ReportLab `Paragraph` rendering; PDF exports are stored privately under `interviews/.../exports/` in S3 and served strictly via short-lived presigned GET URLs after RBAC & assignment checks + audit logging (`interview.report.exported`).
- **Resume Matching & Asynchronous Email Hardening (Phase 6 Implemented)**:
  - **Bounded Resume Parsing & OOXML Safety**: Resume ingestion rejects `.doc`/binaries/path traversal, enforces 10 MiB streaming size limits and leading magic-byte checks, validates DOCX OOXML archive structure & decompressed byte/entry caps against ZIP bombs, and offloads PDF/DOCX extraction via `asyncio.to_thread` with page and character bounds.
  - **Resume Prompt-Injection Defense**: `GeminiResumeMatcher` isolates untrusted resume text, job descriptions, and interview transcripts inside XML delimiters (`<UNTRUSTED_RESUME_TEXT>`, `<UNTRUSTED_JOB_DESCRIPTION>`, `<UNTRUSTED_INTERVIEW_TRANSCRIPT>`), validates outputs via strict Pydantic schemas, and deletes uploaded S3 objects cleanly if AI evaluation or DB persistence fails.
  - **Dual-Stage Email Release & Recipient Authorization**: Both API enqueue (`NotificationService`) and Celery worker execution (`execute_send_notification_job`) enforce active candidate report release (`release_status == "released"`) and verify `to_email` matches the recorded candidate identity (preventing exfiltration to arbitrary third-party recipients and cancelling mid-flight deliveries if revoked).
  - **XSS, Header-Injection & Production Transport Guards**: Candidate emails render exclusively from allowlisted `CandidateReleasedFeedbackSchema` using Jinja2 HTML/XML autoescaping (`autoescape=select_autoescape(["html", "xml"])`), strip CR/LF characters from subjects and addresses, enforce TLS certificates on STARTTLS/SMTPS, prohibit simulated delivery in production, and omit email bodies/credentials from `audit_logs`.
