from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or local .env file."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "TuneFlow"
    api_v1_prefix: str = "/api/v1"
    frontend_origin: str = "http://localhost:5173"
    trusted_proxy_ips: list[str] = ["127.0.0.1", "::1"]

    database_url: str = "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5432/tuneflow"
    db_ready_timeout_seconds: float = 2.0

    log_level: str = "INFO"

    @field_validator("trusted_proxy_ips", mode="before")
    @classmethod
    def parse_trusted_proxies(cls, value: str | list[str]) -> list[str]:
        """Support comma-separated TRUSTED_PROXY_IPS strings from environment files."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Ensure PostgreSQL URLs use the psycopg v3 dialect."""
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
