import pytest
from app.core.config import Settings
from pydantic import ValidationError


def test_default_gemini_model_is_flash() -> None:
    settings = Settings(_env_file=None)
    assert settings.gemini_model == "gemini-2.5-flash"
    assert settings.api_v1_prefix == "/api/v1"


def test_gemini_model_configurable_via_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-pro")
    settings = Settings(_env_file=None)
    assert settings.gemini_model == "gemini-2.5-pro"


def test_cors_origins_csv_parsing() -> None:
    settings = Settings(
        _env_file=None,
        cors_allowed_origins="https://app.example.com, http://localhost:5173",
    )
    assert settings.cors_allowed_origins == [
        "https://app.example.com",
        "http://localhost:5173",
    ]


def test_wildcard_cors_rejected_in_production() -> None:
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        Settings(
            _env_file=None,
            environment="production",
            cors_allowed_origins=["*"],
        )
