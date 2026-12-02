"""Settings, read from environment variables (or a local .env file)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Secrets
    database_url: SecretStr | None = None
    datagov_api_key: SecretStr | None = None
    openaq_api_key: SecretStr | None = None
    firms_map_key: SecretStr | None = None
    hf_token: SecretStr | None = None

    # Settings
    hf_repo_id: str = "your-username/india-aqi"

    # Tunables
    min_forecast_days: int = 90
    max_gap_hours: int = 3
    hourly_retention_days: int = 90
    raw_retention_days: int = 7
    refetch_hours: int = 6
    http_timeout_s: float = 30.0


@lru_cache
def settings() -> Settings:
    return Settings()
