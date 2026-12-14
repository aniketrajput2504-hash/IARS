from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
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
    gemini_timeout_seconds: int = 90
    gemini_max_retries: int = 3
    gemini_max_input_chars: int = 120_000
    gemini_max_output_tokens: int = 4096
    gemini_prompt_version: str = "v1.0"
    groq_api_key: str = ""
    whisper_provider: str = "groq"
    whisper_model: str = "whisper-large-v3"
    whisper_max_chunk_bytes: int = 24 * 1024 * 1024  # Configurable <= Groq 25 MB upload ceiling
    whisper_chunk_overlap_seconds: float = 2.0
    whisper_timeout_seconds: int = 120
    whisper_max_retries: int = 3
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffmpeg_timeout_seconds: int = 300
    ffprobe_timeout_seconds: int = 30
    ai_max_media_duration_seconds: int = 7200
    ai_max_temp_bytes: int = 1024 * 1024 * 1024  # 1 GiB temporary workspace limit per job
    metrics_algorithm_version: str = "v1.0"
    enable_emotion_detection: bool = False  # Disabled by default; never used in suitability scores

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

    # Resume Matching & Email Notifications (Phase 6)
    max_resume_upload_bytes: int = 10 * 1024 * 1024  # 10 MiB
    resume_max_input_chars: int = 40_000
    resume_max_pages: int = 50
    email_provider: Literal["smtp", "ses"] = "smtp"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = False
    smtp_use_ssl: bool = False
    smtp_timeout_seconds: int = 15
    aws_ses_region: str = "us-east-1"
    from_email: str = "noreply@iars.local"
    email_allow_mock_in_dev: bool = False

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

    @field_validator("whisper_max_chunk_bytes")
    @classmethod
    def _validate_whisper_chunk_threshold(cls, value: int) -> int:
        groq_limit = 25 * 1024 * 1024
        if value < 1024 or value > groq_limit:
            raise ValueError(
                f"WHISPER_MAX_CHUNK_BYTES must be between 1024 and {groq_limit} (Groq 25 MB limit)."
            )
        return value

    @field_validator("whisper_chunk_overlap_seconds")
    @classmethod
    def _validate_whisper_overlap(cls, value: float) -> float:
        if value < 0.0 or value > 30.0:
            raise ValueError("WHISPER_CHUNK_OVERLAP_SECONDS must be between 0.0 and 30.0.")
        return value

    @model_validator(mode="after")
    def _validate_production_email_config(self) -> "Settings":
        if self.environment == "production":
            if self.email_allow_mock_in_dev:
                raise ValueError("EMAIL_ALLOW_MOCK_IN_DEV must be false in production.")
            if not self.from_email or self.from_email.endswith(".local"):
                raise ValueError("FROM_EMAIL must be configured with a real domain in production.")
            if self.email_provider == "smtp" and (
                not self.smtp_host or self.smtp_host in {"localhost", "127.0.0.1", "mailpit"}
            ):
                raise ValueError("SMTP_HOST must reference a production SMTP relay in production.")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
