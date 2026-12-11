# 12 — Testing Strategy

> **Current Prototype State**: **Zero automated tests** exist in `C:\Coding\hackathon\new\pseudo-iras\interview-intelligence` (only manual scripts `scratch_debug.py` and `test_keys.py`).  
> **Target State**: Multi-layered automated test suite (`pytest`, `pytest-asyncio`, `httpx`, `testcontainers` / Docker Postgres+Redis, `vitest`, `playwright`) enforced in CI.

---

## 1. Test Pyramid & Coverage Targets

| Layer | Tools | Scope | Target Coverage / Gate |
|---|---|---|---|
| **Unit Tests** | `pytest`, `unittest.mock`, `vitest` | Pure domain logic: Argon2id/JWT helpers, RBAC policy checks, audio metrics (`WPM`, filler regex, Whisper-gap pause math), report builder, Pydantic validation, React components | **>= 85%** on `core/` and domain services |
| **Integration Tests** | `pytest` + `httpx.AsyncClient` + PostgreSQL + Redis + MinIO (or moto) | FastAPI endpoints, Alembic migrations, Auth rotation/reuse detection, Outbox + Celery eager/worker execution, S3 presign/upload confirm | **>= 80%** overall backend line coverage |
| **Contract Tests** | `pytest` + OpenAPI schema / Golden JSON fixtures | Preserved **8 legacy `/api/*` contracts** + **23 `/api/v1/*` schemas** + Gemini/Whisper JSON response schema parsing | **100%** of 23 endpoints covered |
| **End-to-End (E2E)** | `Playwright` against Docker Compose stack | Login -> Presign upload -> Poll task -> View report & transcript -> Resume match -> Email queue -> Logout | Critical happy paths + RBAC negative tests |
| **Load & Performance** | `Locust` / `k6` | Concurrent dashboard reads, presign bursts, and multi-worker Celery throughput | API p95 < 250ms; 0 failed healthchecks |

---

## 2. Mocking Strategy for External Dependencies

In CI and standard test runs, **never call live paid APIs (`Groq`, `Gemini`, `AWS SES`)**:
1. **AI Clients**: Inject protocol/interface adapters (`TranscriptionClient`, `ScorerClient`, `ResumeMatcherClient`) overridden in tests with deterministic fakes returning realistic golden payloads (including edge cases: empty transcript, malformed JSON retry, `429 RateLimitError`).
2. **FFmpeg**: Unit tests mock `subprocess.run` for command construction and error handling; a dedicated `@pytest.mark.media` integration test runs real `ffmpeg`/`ffprobe` on a tiny 1-second generated sine-wave `.wav`/`.mp4` fixture.
3. **S3, Celery & SMTP**: Preliminary tests run against `FakeBotoS3Client` (in-memory `boto3` client stub), controlled AI pipeline port test doubles, and `OutboxRelayService` with pluggable test publishers (`tests/integration/test_tasks_and_outbox.py`). Mocked/eager Celery tests are **preliminary only** and do not substitute for live distributed Celery + Redis + PostgreSQL verification (`@pytest.mark.celery_live` when `TEST_LIVE_CELERY=1`), live MinIO (`@pytest.mark.minio`), and Mailpit/SMTP sink.

---

## 3. Critical Regression Scenarios (Derived from Baseline Defects)

1. **Restored `analyzer.py` Regression Test**: Verify `analyze_transcript()` parses valid Gemini JSON, rejects prompt-injected outputs failing Pydantic bounds, and retries on transient errors.
2. **Duration & WPM Regression Test**: Verify `ffprobe` extracts non-zero duration on valid `.wav`/`.mp3`/`.mp4` and falls back to Whisper `segments[-1]["end"]` when container metadata is missing (preventing `duration_seconds: 0.0` bug).
3. **Refresh Token Reuse Test**: Presenting a rotated refresh token revokes the entire `family_id` and rejects subsequent refreshes with `401`.
4. **RBAC Isolation Test**: `interviewer` A cannot `GET`, `analyze`, `export`, or `DELETE` an interview not assigned to them (`403`).
5. **Legacy `/api/*` Parity Test**: All 8 legacy paths continue returning expected response shapes.

---

## 4. CI Quality Gates (Pull Request Checklist)

Every PR must pass all checks in GitHub Actions (see [13 — Deployment](13_DEPLOYMENT.md) for the CI/CD workflow diagram):
1. `ruff check` & `ruff format --check` (lint & formatting)
2. `mypy app` (static type checking)
3. `alembic upgrade head && alembic downgrade base && alembic upgrade head` (migration reversibility test)
4. `pytest --cov=app --cov-fail-under=80` (unit + integration + contract suites)
5. `npm run lint && npm run typecheck && npm test && npm run build` (React frontend)
6. `pip-audit` & Trivy image vulnerability scan
