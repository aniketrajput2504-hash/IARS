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

    # Auth (used in Phase 2+)
    jwt_algorithm: str = "HS256"
    jwt_secret_key: str = "change-me-in-production-use-32-plus-byte-secret"
    jwt_issuer: str = "iars-api"
    jwt_audience: str = "iars-clients"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7

    # AI Providers (configurable via env vars; Decision 3 default = gemini-2.5-flash)
    gemini_model: str = "gemini-2.5-flash"
    gemini_api_key: str = ""
    groq_api_key: str = ""

    # Storage (Phase 3+)
    s3_bucket: str = "iars-dev-media"
    s3_region: str = "us-east-1"
    s3_endpoint_url: str | None = "http://localhost:9000"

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


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
