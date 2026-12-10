import logging
import secrets
from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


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

    database_url: str = "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow"
    db_ready_timeout_seconds: float = 2.0

    log_level: str = "INFO"

    media_backend: Literal["local"] = "local"
    local_media_root: str = "./data/media"
    media_url_ttl_seconds: int = 600
    media_signing_secret: str = ""
    playback_rate_limit_per_minute: int = 30

    session_cookie_name: str = "tuneflow_session"
    session_ttl_hours: int = 168
    session_cookie_secure: bool = False
    session_last_seen_update_interval_seconds: int = 300

    password_hasher: Literal["argon2"] = "argon2"
    argon2_time_cost: int = 3
    argon2_memory_cost: int = 65536
    argon2_parallelism: int = 4
    argon2_max_concurrency: int = 4
    argon2_acquire_timeout_seconds: float = 2.0
    argon2_execution_timeout_seconds: float = 5.0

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

    @model_validator(mode="after")
    def validate_media_signing_secret(self) -> "Settings":
        """Require a >=32-byte MEDIA_SIGNING_SECRET in production; ephemeral in dev/test."""
        self.media_signing_secret = self.media_signing_secret.strip()
        if self.app_env == "production":
            if len(self.media_signing_secret.encode("utf-8")) < 32:
                raise ValueError(
                    "MEDIA_SIGNING_SECRET must be configured and at least 32 bytes in production"
                )
        elif not self.media_signing_secret:
            self.media_signing_secret = secrets.token_urlsafe(32)
            logger.warning(
                "MEDIA_SIGNING_SECRET is unset; generated ephemeral per-process secret for %s",
                self.app_env,
            )
        return self

    @model_validator(mode="after")
    def validate_auth_and_argon2_settings(self) -> "Settings":
        """Validate session cookie security and Argon2id resource-protection parameters."""
        if not self.session_cookie_name.strip():
            raise ValueError("SESSION_COOKIE_NAME must not be empty")
        if self.session_ttl_hours <= 0:
            raise ValueError("SESSION_TTL_HOURS must be positive")
        if self.session_last_seen_update_interval_seconds < 0:
            raise ValueError("SESSION_LAST_SEEN_UPDATE_INTERVAL_SECONDS must be non-negative")
        if self.app_env == "production":
            if "session_cookie_secure" in self.model_fields_set and not self.session_cookie_secure:
                raise ValueError("SESSION_COOKIE_SECURE must be true in production")
            self.session_cookie_secure = True
        if self.argon2_time_cost < 2:
            raise ValueError("ARGON2_TIME_COST must be >= 2")
        if self.argon2_memory_cost < 19456:
            raise ValueError("ARGON2_MEMORY_COST must be >= 19456 KiB (19 MiB)")
        if self.argon2_parallelism < 1:
            raise ValueError("ARGON2_PARALLELISM must be >= 1")
        if self.argon2_max_concurrency < 1:
            raise ValueError("ARGON2_MAX_CONCURRENCY must be >= 1")
        if self.argon2_acquire_timeout_seconds <= 0:
            raise ValueError("ARGON2_ACQUIRE_TIMEOUT_SECONDS must be positive")
        if self.argon2_execution_timeout_seconds <= 0:
            raise ValueError("ARGON2_EXECUTION_TIMEOUT_SECONDS must be positive")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
