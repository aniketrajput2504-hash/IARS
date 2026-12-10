# 01 — Project Overview

## 1. Executive Summary

The **Interview Intelligence & Analysis System (IARS)** is an AI-powered platform that automates the evaluation of candidate interviews and resumes. It ingests audio/video interview recordings and candidate resumes, performs speech-to-text transcription, computes quantitative linguistic and delivery metrics, evaluates emotional cues, scores candidate competency across eight structured dimensions using LLMs, and produces actionable reports for hiring teams and candidates.

This document establishes the baseline audit of the **existing prototype** (inspected in read-only mode) and defines the scope of the **target production upgrade**.

---

## 2. Inspected Baseline Inventory (Existing System)

### 2.1 Codebase Location & State
- **Active Prototype Inspected**: `C:\Coding\hackathon\new\pseudo-iras\interview-intelligence`
- **Abandoned / Empty Scaffold**: `C:\Coding\hackathon\IRAs\interview-intelligence` (all files are 0 bytes; non-functional placeholder layout)
- **Frontend Directory**: `C:\Coding\hackathon\frontend` (empty; no UI exists)
- **Target Workspace**: `c:\Coding\project` (initialized in Phase 0 for documentation and upgraded architecture)

### 2.2 Existing Folder Structure (`new/pseudo-iras/interview-intelligence`)
```text
interview-intelligence/
├── .gitignore                        # Only ignores .env
├── architecture.md                   # Basic ASCII tree
├── README.md                         # Empty (0 bytes)
├── requirements.txt                  # 12 pinned/minimum packages
└── backend/
    ├── main.py                       # FastAPI v1.0.0 entrypoint, wildcard CORS, 5 routers
    ├── requirements.txt              # Empty (0 bytes)
    ├── scratch_debug.py              # Ad-hoc HTTP test script
    ├── test_keys.py                  # Groq/Gemini API key smoke script
    ├── models/schemas.py             # 10 Pydantic models
    ├── routes/
    │   ├── upload.py                 # POST /api/upload/
    │   ├── analyze.py                # POST /api/analyze/
    │   ├── dashboard.py              # GET /, GET /{session_id}, DELETE /{session_id}
    │   ├── email.py                  # POST /api/email/send
    │   └── resume.py                 # POST /api/resume/upload-and-match, /match-with-session
    ├── services/
    │   ├── transcription.py          # Groq Whisper (whisper-large-v3), 25MB limit
    │   ├── analyzer.py               # [DEFECT] Overwritten with Claude resume matcher code
    │   ├── audio_metrics.py          # pydub duration, regex filler words, WPM, TTR
    │   ├── emotion_detector.py       # FFmpeg frame capture + Gemini Vision + audio stub
    │   ├── resume_matcher.py         # pdfplumber/python-docx + Gemini ATS matching
    │   ├── email_service.py          # Jinja2 HTML + smtplib (mock fallback when unconfigured)
    │   └── report.py                 # Report assembler & display formatter
    ├── utils/
    │   ├── file_handler.py           # Local disk storage + in-memory _session_index dict
    │   ├── video_utils.py            # FFmpeg/ffprobe subprocess wrappers
    │   └── helpers.py                # General helpers (mostly unused)
    ├── uploads/                      # Uploaded media & resumes stored directly in repo
    ├── outputs/                      # Generated <session_id>.json reports on disk
    └── sample_data/                  # Sample audio files stored in repo
```

### 2.3 Existing Dependencies (`requirements.txt`)
- Web: `fastapi>=0.111.0`, `uvicorn[standard]>=0.29.0`, `python-multipart>=0.0.9`, `aiofiles>=23.2.1`
- AI: `google-generativeai>=0.7.0` (legacy Gemini SDK), `groq>=0.9.0`
- Media & Docs: `pydub>=0.25.1`, `pdfplumber>=0.11.0`, `python-docx>=1.1.2`
- Templating & Validation: `jinja2>=3.1.4`, `pydantic[email]>=2.7.0`, `python-dotenv>=1.0.1`

### 2.4 Existing 8 API Operations (+ Root Health)
1. `GET /` — Root health message (`main.py`) *(unversioned health check)*
2. `POST /api/upload/` — Upload interview audio/video to local disk
3. `POST /api/analyze/` — Synchronously execute full transcription + metrics + emotion + AI scoring + report write
4. `GET /api/dashboard/` — List all saved JSON report summaries from `outputs/`
5. `GET /api/dashboard/{session_id}` — Fetch display-formatted report JSON
6. `DELETE /api/dashboard/{session_id}` — Delete uploaded media & report JSON
7. `POST /api/email/send` — Send HTML email report via SMTP (or mock log)
8. `POST /api/resume/upload-and-match` — Parse resume and match against job role
9. `POST /api/resume/match-with-session` — Parse resume and match against job role + existing session transcript

---

## 3. Critical Gaps & Defects Identified in Baseline

| Category | Observed Finding | Impact |
|---|---|---|
| **Broken Core Service** | `backend/services/analyzer.py` (modified 2026-04-19) contains Anthropic Claude `match_resume_to_role` code instead of `analyze_transcript()`, and `anthropic` is missing from `requirements.txt`. | `POST /api/analyze/` fails at import time (`ImportError: cannot import name 'analyze_transcript'`). |
| **Audio Duration Bug** | Sample output `898030f7-5590-46c9-8894-a73dd8c41bc9.json` shows `duration_seconds: 0.0` and `speech_pace_wpm: 0.0` despite 397 words transcribed. | `pydub` silently swallows exceptions and returns `0.0`, corrupting WPM metrics. |
| **No Database** | Local JSON files + in-memory `_session_index` dict; `os.listdir(OUTPUT_DIR)` on every list call. | Data loss on ephemeral disks, race conditions, no relational queries or user ownership. |
| **No AuthN / AuthZ** | Zero authentication; `allow_origins=["*"]` with `allow_credentials=True` (invalid CORS spec for browsers). | Anyone can read, delete, or email any candidate's interview report. |
| **Synchronous Execution** | `POST /api/analyze/` blocks an HTTP worker for the entire FFmpeg + Whisper + Vision + LLM pipeline. | HTTP timeouts, poor concurrency, no retries or progress tracking. |
| **Memory & Disk Leaks** | `await file.read()` buffers entire uploads in RAM; `extract_frames_from_video` creates `tempfile.mkdtemp` directories without cleanup; `delete_session_files` leaks `_audio.wav` and resume files. | OOM crashes on large videos and disk exhaustion. |
| **No Frontend / Tests / CI** | Empty `frontend/`, zero automated unit/integration tests, no Docker/Alembic/CI. | Cannot verify regressions or deploy reliably. |

---

## 4. Target Production Vision

The upgraded IARS platform transforms this hackathon prototype into a production-ready **Modular Monolith** with:
1. **Persistent Multi-Tenant Data Layer**: PostgreSQL 16 with 7 core tables (`users`, `interviews`, `transcripts`, `metrics`, `reports`, `resumes`, `tasks`) and 4 supporting tables (`refresh_tokens`, `interview_assignments`, `audit_logs`, `outbox_events`), managed via Alembic.
2. **Defense-in-Depth Security**: Argon2id password hashing, short-lived JWT access tokens + rotated opaque refresh tokens, 4-role RBAC (`admin`, `recruiter`, `interviewer`, `candidate`), strict CORS, rate limiting, and audit logs.
3. **Scalable Async Processing**: Redis + Celery workers across isolated queues (`media`, `ai`, `notifications`, `maintenance`) backed by a Transactional Outbox.
4. **Cloud Object Storage**: AWS S3 presigned direct uploads/downloads with SSE encryption and lifecycle retention rules.
5. **Stabilized AI Pipeline**: Restored & upgraded Gemini scoring (`google-genai` structured JSON schemas), Whisper `verbose_json` segment timestamps for real pause/WPM metrics, FFprobe duration fallback, and bounded temp-file cleanup.
6. **Backward-Compatible API Expansion**: Preserves all 8 existing `/api/*` operations while introducing the full 23-operation `/api/v1/*` surface.
7. **Modern React Frontend & AWS Deployment**: TypeScript React SPA, Dockerized services, Nginx reverse proxy, GitHub Actions CI/CD, and structured observability.
