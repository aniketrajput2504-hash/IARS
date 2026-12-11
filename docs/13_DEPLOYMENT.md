# 13 — Deployment & CI/CD Architecture

> **Current Prototype State**: Local `uvicorn main:app --reload` with no Dockerfile, no Nginx config, no CI/CD, and no cloud infrastructure.  
> **Target State**: Multi-container **Docker** packaging, **Nginx** reverse proxy, **AWS** production topology (**EC2** initial Docker deployment designed for seamless migration to **ECS Fargate** + RDS PostgreSQL + ElastiCache Redis + S3 + CloudFront), and **GitHub Actions** CI/CD.

---

## 1. Local Development vs. Production Topology

- **Local Development (`docker-compose.yml` — Implemented through Phase 4)**:
  - `backend`: FastAPI (`uvicorn` on port `8000` with `alembic upgrade head`, `stop_grace_period: 30s`)
  - `outbox-relay`: Independent Python daemon polling PostgreSQL `outbox_events` (`python -m app.modules.tasks.outbox_relay`)
  - `worker-media`: Celery worker consuming `media` queue (`--concurrency=2`, `stop_grace_period: 60s`)
  - `worker-ai`: Celery worker consuming `ai,notifications` queues (`--concurrency=2`, `stop_grace_period: 60s`)
  - `worker-maintenance`: Celery worker consuming `maintenance` queue (`--concurrency=1`, `stop_grace_period: 60s`)
  - `beat`: Celery Beat maintenance scheduler (`reap_stuck_tasks`, `recover_outbox_events`, `cleanup_worker_temp_files`, `cleanup_stale_pending_uploads`)
  - `postgres`: PostgreSQL 16 with persistent volume
  - `redis`: Redis 7
  - `minio` + `minio-init`: S3-compatible local object store auto-creating private `iars-dev-media` bucket
  - *(Planned in later phases: `nginx` in Phase 8, `mailpit` in Phase 6)*

---

## 2. AWS Production Deployment Architecture

```mermaid
flowchart TB
    Users["Users (Browsers / API Clients)"] --> Route53["Route 53 + ACM TLS"]
    Route53 --> CloudFront["CloudFront CDN (React Static Build on S3)"]
    Route53 --> ALB["Application Load Balancer (HTTPS)"]

    subgraph VPC["AWS VPC (Multi-AZ)"]
        subgraph PublicSubnets["Public Subnets"]
            ALB
            NAT["NAT Gateway"]
        end

        subgraph PrivateAppSubnets["Private App Subnets (Docker on EC2 -> Future ECS Fargate)"]
            NginxECS["Nginx + FastAPI API Container"]
            MediaWorker["Celery Media Worker (FFmpeg)"]
            AIWorker["Celery AI Worker (Whisper / Gemini)"]
            BeatECS["Celery Beat + Outbox Relay"]
        end

        subgraph PrivateDataSubnets["Private Data Subnets"]
            RDS["AWS RDS PostgreSQL 16 (Multi-AZ)"]
            ElastiCache["AWS ElastiCache Redis 7"]
        end
    end

    S3Media["AWS S3 Bucket (Encrypted Media, Resumes, Exports)"]
    Secrets["AWS Secrets Manager"]
    CW["CloudWatch Logs & Alarms"]
    External["Groq Whisper / Google Gemini / AWS SES"]

    ALB --> NginxECS
    NginxECS --> RDS
    NginxECS --> ElastiCache
    NginxECS --> S3Media
    MediaWorker --> RDS
    MediaWorker --> ElastiCache
    MediaWorker --> S3Media
    AIWorker --> RDS
    AIWorker --> ElastiCache
    AIWorker --> S3Media
    AIWorker --> NAT --> External
    BeatECS --> RDS
    BeatECS --> ElastiCache
    NginxECS -.-> Secrets
    AIWorker -.-> Secrets
    NginxECS -.-> CW
    AIWorker -.-> CW
```

---

## 3. CI/CD Pipeline

```mermaid
flowchart LR
    PR["Push / Pull Request to main"] --> Lint["Lint & Typecheck (ruff, mypy, eslint, tsc)"]
    Lint --> SecurityScan["SAST & Dependency Audit (pip-audit, npm audit)"]
    SecurityScan --> DBMigrateTest["Alembic Upgrade/Downgrade Check (Postgres Service)"]
    DBMigrateTest --> UnitIntTests["Pytest Unit + Integration + Contract (>= 80% cov) & Vitest"]
    UnitIntTests --> BuildPush["Docker Multi-Stage Build & Trivy Scan -> Push to AWS ECR"]
    BuildPush --> Staging["Deploy to Staging ECS + Run Alembic Migrations + Playwright E2E"]
    Staging --> Approval{"Manual Production Gate"}
    Approval -->|"Approved"| ProdMigrate["Run Production Alembic Migration Task"]
    ProdMigrate --> ProdDeploy["Rolling ECS Deploy (API + Workers + Beat) & S3/CloudFront Sync"]
    ProdDeploy --> Smoke["Post-Deploy /api/v1/health Smoke Check"]
```

---

## 4. Zero-Downtime Rollout Rules

1. **Backward-Compatible Migrations First**: Expand-and-contract Alembic migrations run as a dedicated pre-deployment ECS one-off task before new API/worker containers roll out.
2. **Graceful Worker Shutdown**: Celery workers handle `SIGTERM` via warm shutdown (`--time-limit` + `acks_late`) so in-flight AI jobs finish or cleanly re-queue without corrupting state.
3. **Health Checks**: ALB targets `/api/v1/health` with readiness verification (DB + Redis connectivity) before shifting traffic.
