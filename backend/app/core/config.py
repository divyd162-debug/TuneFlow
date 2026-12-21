import logging
import secrets
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)
_PLACEHOLDER_CSRF_SECRET = "replace_with_random_32_byte_hex_secret"
_PLACEHOLDER_RATE_LIMIT_SECRET = "replace_with_random_32_byte_rate_limit_secret"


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

    csrf_cookie_name: str = "tuneflow_csrf"
    preauth_nonce_cookie_name: str = "tuneflow_preauth_nonce"
    csrf_secret: str = ""
    csrf_token_ttl_seconds: int = 3600

    rate_limit_key_secret: str = ""
    auth_login_ip_rate_limit: int = 10
    auth_login_ip_window_seconds: int = 60
    auth_login_account_rate_limit: int = 5
    auth_login_account_window_seconds: int = 900
    auth_register_ip_rate_limit: int = 5
    auth_register_ip_window_seconds: int = 900
    auth_logout_ip_rate_limit: int = 10
    auth_logout_ip_window_seconds: int = 60
    auth_csrf_ip_rate_limit: int = 60
    auth_csrf_ip_window_seconds: int = 60
    # Aggregate bucket ceiling across all single-worker rate limiters (~20 MiB RAM peak).
    rate_limit_max_total_buckets: int = 20_000

    password_hasher: Literal["argon2"] = "argon2"
    argon2_time_cost: int = 3
    argon2_memory_cost: int = 65536
    argon2_parallelism: int = 4
    argon2_max_concurrency: int = 4
    argon2_acquire_timeout_seconds: float = 2.0
    argon2_execution_timeout_seconds: float = 5.0

    max_playlists_per_user: int = 100
    max_playlist_tracks: int = 500

    playback_events_rate_limit: int = 30
    playback_events_window_seconds: int = 60
    play_events_retention_days: int = 90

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
    def validate_frontend_origin_and_csrf_settings(self) -> "Settings":
        """Validate canonical FRONTEND_ORIGIN and CSRF signing/cookie configuration."""
        raw_origin = self.frontend_origin.strip()
        if not raw_origin or raw_origin == "*" or raw_origin.lower() == "null":
            raise ValueError("FRONTEND_ORIGIN must be an explicit non-wildcard origin")

        parsed = urlsplit(raw_origin)
        scheme = parsed.scheme.lower()
        if (
            scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("FRONTEND_ORIGIN must be a valid scheme://host[:port] origin")
        if parsed.path == "/":
            raise ValueError("FRONTEND_ORIGIN must not include a trailing path or slash")
        if self.app_env == "production" and scheme != "https":
            raise ValueError("FRONTEND_ORIGIN must use https:// in production")

        self.frontend_origin = f"{scheme}://{parsed.netloc.lower()}"

        self.csrf_cookie_name = self.csrf_cookie_name.strip()
        self.preauth_nonce_cookie_name = self.preauth_nonce_cookie_name.strip()
        if not self.csrf_cookie_name:
            raise ValueError("CSRF_COOKIE_NAME must not be empty")
        if not self.preauth_nonce_cookie_name:
            raise ValueError("PREAUTH_NONCE_COOKIE_NAME must not be empty")
        if (
            len(
                {
                    self.session_cookie_name.strip(),
                    self.csrf_cookie_name,
                    self.preauth_nonce_cookie_name,
                }
            )
            < 3
        ):
            raise ValueError(
                "SESSION_COOKIE_NAME, CSRF_COOKIE_NAME, "
                "and PREAUTH_NONCE_COOKIE_NAME must be distinct"
            )
        if self.csrf_token_ttl_seconds <= 0:
            raise ValueError("CSRF_TOKEN_TTL_SECONDS must be positive")

        self.csrf_secret = self.csrf_secret.strip()
        if self.app_env == "production":
            if (
                self.csrf_secret == _PLACEHOLDER_CSRF_SECRET
                or len(self.csrf_secret.encode("utf-8")) < 32
            ):
                raise ValueError(
                    "CSRF_SECRET must be configured, non-placeholder, "
                    "and at least 32 bytes in production"
                )
        elif not self.csrf_secret or self.csrf_secret == _PLACEHOLDER_CSRF_SECRET:
            self.csrf_secret = secrets.token_urlsafe(32)
            logger.warning(
                "CSRF_SECRET is unset/placeholder; generated ephemeral per-process secret for %s",
                self.app_env,
            )

        self.rate_limit_key_secret = self.rate_limit_key_secret.strip()
        if self.app_env == "production":
            if (
                self.rate_limit_key_secret
                in {_PLACEHOLDER_RATE_LIMIT_SECRET, _PLACEHOLDER_CSRF_SECRET}
                or len(self.rate_limit_key_secret.encode("utf-8")) < 32
            ):
                raise ValueError(
                    "RATE_LIMIT_KEY_SECRET must be configured, non-placeholder, "
                    "and at least 32 bytes in production"
                )
            if self.rate_limit_key_secret == self.csrf_secret:
                raise ValueError("RATE_LIMIT_KEY_SECRET must differ from CSRF_SECRET")
        elif not self.rate_limit_key_secret or self.rate_limit_key_secret in {
            _PLACEHOLDER_RATE_LIMIT_SECRET,
            _PLACEHOLDER_CSRF_SECRET,
        }:
            self.rate_limit_key_secret = secrets.token_urlsafe(32)
            while self.rate_limit_key_secret == self.csrf_secret:
                self.rate_limit_key_secret = secrets.token_urlsafe(32)
            logger.warning(
                "RATE_LIMIT_KEY_SECRET unset/placeholder; generated ephemeral secret for %s",
                self.app_env,
            )
        elif self.rate_limit_key_secret == self.csrf_secret:
            raise ValueError("RATE_LIMIT_KEY_SECRET must differ from CSRF_SECRET")

        for attr_name in (
            "auth_login_ip_rate_limit",
            "auth_login_ip_window_seconds",
            "auth_login_account_rate_limit",
            "auth_login_account_window_seconds",
            "auth_register_ip_rate_limit",
            "auth_register_ip_window_seconds",
            "auth_logout_ip_rate_limit",
            "auth_logout_ip_window_seconds",
            "auth_csrf_ip_rate_limit",
            "auth_csrf_ip_window_seconds",
        ):
            if getattr(self, attr_name) <= 0:
                raise ValueError(f"{attr_name.upper()} must be positive")
        if self.rate_limit_max_total_buckets < 60:
            raise ValueError("RATE_LIMIT_MAX_TOTAL_BUCKETS must be >= 60")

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

    @model_validator(mode="after")
    def validate_playlist_settings(self) -> "Settings":
        """Validate positive playlist and track capacity limits without artificial upper caps."""
        if self.max_playlists_per_user < 1:
            raise ValueError("MAX_PLAYLISTS_PER_USER must be >= 1")
        if self.max_playlist_tracks < 1:
            raise ValueError("MAX_PLAYLIST_TRACKS must be >= 1")
        return self

    @model_validator(mode="after")
    def validate_playback_events_settings(self) -> "Settings":
        """Validate positive playback-event rate-limit and retention settings."""
        if self.playback_events_rate_limit < 1:
            raise ValueError("PLAYBACK_EVENTS_RATE_LIMIT must be >= 1")
        if self.playback_events_window_seconds < 1:
            raise ValueError("PLAYBACK_EVENTS_WINDOW_SECONDS must be >= 1")
        if self.play_events_retention_days < 1:
            raise ValueError("PLAY_EVENTS_RETENTION_DAYS must be >= 1")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
