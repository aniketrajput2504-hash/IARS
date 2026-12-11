from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "Interview Intelligence & Analysis System"
    app_version: str = "2.0.0"
    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = False
    log_level: str = "INFO"

    # HTTP & CORS
    api_v1_prefix: str = "/api/v1"
    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost:3000"]
    )

    # PostgreSQL
    database_url: str = "postgresql+asyncpg://iars:iars_dev_password@localhost:5432/iars_db"
    database_sync_url: str = "postgresql+psycopg://iars:iars_dev_password@localhost:5432/iars_db"
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Auth (Phase 2)
    jwt_algorithm: str = "HS256"
    jwt_secret_key: str = "dev-only-insecure-secret-key-change-before-prod-32bytes"
    jwt_issuer: str = "iars-api"
    jwt_audience: str = "iars-clients"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    auth_rate_limit_max_requests: int = 5
    auth_rate_limit_window_seconds: int = 60
    cookie_secure: bool = False

    # AI Providers (configurable via env vars; Decision 3 default = gemini-2.5-flash)
    gemini_model: str = "gemini-2.5-flash"
    gemini_api_key: str = ""
    groq_api_key: str = ""

    # Storage (Phase 3+)
    s3_bucket: str = "iars-dev-media"
    s3_region: str = "us-east-1"
    s3_endpoint_url: str | None = "http://localhost:9000"
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    s3_use_path_style: bool = True
    s3_sse_algorithm: str | None = None
    s3_presign_upload_expire_seconds: int = 900
    s3_presign_download_expire_seconds: int = 300
    max_interview_upload_bytes: int = 500 * 1024 * 1024  # 500 MB
    upload_chunk_size_bytes: int = 8 * 1024 * 1024  # 8 MiB multipart part size

    # Celery & Outbox (Phase 4)
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"
    celery_worker_concurrency: int = 2
    celery_soft_time_limit_seconds: int = 300
    celery_time_limit_seconds: int = 360
    celery_media_soft_time_limit_seconds: int = 600
    celery_media_time_limit_seconds: int = 660
    celery_task_max_retries: int = 3
    outbox_poll_interval_seconds: float = 1.0
    outbox_claim_ttl_seconds: int = 60
    outbox_batch_size: int = 25
    outbox_max_retries: int = 10
    task_lease_ttl_seconds: int = 300
    stuck_task_reap_interval_seconds: int = 60
    pending_upload_stale_hours: int = 2
    worker_temp_dir: str = "/tmp/iars-workers"
    worker_temp_max_age_seconds: int = 3600

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("cors_allowed_origins")
    @classmethod
    def _reject_wildcard_in_production(cls, value: list[str], info) -> list[str]:
        env = info.data.get("environment", "development")
        if env == "production" and "*" in value:
            raise ValueError("Wildcard CORS origin '*' is not permitted in production.")
        return value

    @field_validator("jwt_secret_key")
    @classmethod
    def _validate_jwt_secret_in_deployed_envs(cls, value: str, info) -> str:
        env = info.data.get("environment", "development")
        if env in {"staging", "production"} and (
            len(value) < 32 or "change-me" in value or "dev-only" in value
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be >= 32 characters and non-default in staging/production."
            )
        return value


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
