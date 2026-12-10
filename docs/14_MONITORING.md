# 14 — Monitoring & Observability

> **Current Prototype State**: Unstructured `print()` statements in `email_service.py` and `video_utils.py`, an unused `logger.py` placeholder in the empty `IRAs` scaffold, and no metrics, tracing, or healthchecks.  
> **Target State**: Structured JSON logging, Prometheus / CloudWatch metrics, distributed correlation IDs, Celery task visibility, and actionable SLO alerts.

---

## 1. Three Pillars of Observability

### 1.1 Structured Logging (`structlog`)
Every log line emitted by FastAPI, Nginx, and Celery workers is single-line JSON containing:
- `timestamp` (UTC ISO-8601)
- `level` (`INFO | WARNING | ERROR`)
- `service` (`iars-api | iars-worker-media | iars-worker-ai | iars-worker-notify`)
- `request_id` / `correlation_id` (propagated from HTTP `X-Request-ID` header into Celery task headers)
- `user_id`, `interview_id`, `task_id` (when applicable)
- `event`, `duration_ms`, `status_code`
- **Redaction Filter**: Strips `Authorization` headers, cookies, passwords, API keys, and masks emails (`mask_email`).

### 1.2 Metrics (`prometheus-fastapi-instrumentator` + Celery Exporter / CloudWatch)

| Metric Name | Type | Labels | Purpose |
|---|---|---|---|
| `iars_http_requests_total` | Counter | `method, route, status_code` | Request rate & 4xx/5xx error rate |
| `iars_http_request_duration_seconds` | Histogram | `method, route` | API p50/p95/p99 latency SLO tracking |
| `iars_celery_tasks_total` | Counter | `task_name, queue, status` | Completed, retried, failed, dead-lettered counts |
| `iars_celery_task_duration_seconds` | Histogram | `task_name, stage` | Breakdown of FFmpeg, Whisper, Gemini, Email durations |
| `iars_celery_queue_depth` | Gauge | `queue` | Autoscaling trigger for `media` and `ai` workers |
| `iars_outbox_pending_events` | Gauge | — | Detects outbox relay stalls immediately |
| `iars_ai_provider_calls_total` | Counter | `provider, model, outcome` | Tracks Groq/Gemini latency, errors, and rate limits (`429`) |

### 1.3 Dashboards & Celery Visibility
- **Local / Internal**: Flower UI (restricted to internal VPN/admin auth) + Grafana dashboards.
- **AWS Production**: CloudWatch Container Insights + Custom Metrics + Log Insights queries.

---

## 2. Alerting Rules & Thresholds

| Alert | Condition | Severity | Response Action |
|---|---|---|---|
| **API 5xx Spike** | 5xx rate > 2% for 5 minutes | **P1 (Critical)** | Check API logs, DB/Redis health, recent deploy rollback |
| **API Latency Degradation** | `GET /api/v1/interviews` or `/auth/login` p95 > 1000ms for 5 min | **P2 (High)** | Inspect slow SQL queries, RDS CPU, connection pool saturation |
| **Dead-Lettered Tasks** | Any task moves to `dead_lettered` (or DLQ > 0) | **P2 (High)** | Inspect `tasks.error_message` & provider status; retry via `/tasks/{id}/retry` |
| **Outbox Relay Stall** | `iars_outbox_pending_events > 20` or oldest pending > 60s | **P1 (Critical)** | Verify `beat` / outbox relay container health and Redis connectivity |
| **AI Provider Rate Limit / Auth Error** | `401` from Groq/Gemini or `429` > 10% for 5 min | **P1 / P2** | Rotate/verify API key in Secrets Manager or throttle worker concurrency |
| **RDS / Redis Saturation** | DB connections > 80% max or Redis memory > 80% | **P2 (High)** | Tune pool sizes (`SQLAlchemy`), scale RDS/ElastiCache instance |
