"""Pydantic request and response schemas for playback URLs, events, and history."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.modules.catalog.schemas import TrackSummary

PlayEventSource = Literal[
    "home",
    "album",
    "artist",
    "search",
    "playlist",
    "liked",
    "recently_played",
    "queue",
    "player",
]
PlayEventRecordReason = Literal["recorded", "deduplicated", "below_threshold"]

MAX_STARTED_AT_FUTURE_SKEW = timedelta(minutes=5)
MAX_STARTED_AT_AGE = timedelta(days=7)


def _utc_now() -> datetime:
    """Return current UTC time (indirected for deterministic unit testing)."""
    return datetime.now(UTC)


class PlaybackUrlResponse(BaseModel):
    """Response payload for POST /tracks/{track_id}/playback-url."""

    track_id: uuid.UUID
    url: str
    expires_at: datetime
    content_type: str
    duration_ms: int


class PlayEventCreateRequest(BaseModel):
    """Payload to record a single untrusted playback telemetry event."""

    model_config = ConfigDict(extra="forbid")

    track_id: uuid.UUID
    idempotency_key: str = Field(
        min_length=8,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]{8,64}$",
    )
    played_ms: int = Field(ge=0, strict=True)
    started_at: AwareDatetime
    source: PlayEventSource | None = None

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def strip_idempotency_key(cls, value: object) -> object:
        """Trim surrounding whitespace before length and pattern validation."""
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("started_at", mode="before")
    @classmethod
    def require_timestamp_input_type(cls, value: object) -> object:
        """Reject numeric epoch values/strings, booleans, dates, and non-timestamp inputs."""
        if not isinstance(value, (datetime, str)):
            raise ValueError("started_at must be an ISO 8601 timestamp string or datetime")
        if isinstance(value, str):
            try:
                float(value)
            except ValueError:
                return value
            raise ValueError(
                "started_at must be an ISO 8601 timestamp string with timezone, not a number"
            )
        return value

    @field_validator("started_at")
    @classmethod
    def validate_and_normalize_started_at(cls, value: datetime) -> datetime:
        """Normalize timezone-aware started_at to UTC and enforce drift/age bounds."""
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("started_at must be timezone-aware")

        normalized = value.astimezone(UTC)
        now_utc = _utc_now()
        if normalized > now_utc + MAX_STARTED_AT_FUTURE_SKEW:
            raise ValueError("started_at must not be more than 5 minutes in the future")
        if normalized < now_utc - MAX_STARTED_AT_AGE:
            raise ValueError("started_at must not be older than 7 days")
        return normalized


class PlayEventRead(BaseModel):
    """Persisted play event representation returned after ingestion or deduplication."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    track_id: uuid.UUID
    idempotency_key: str
    started_at: datetime
    played_ms: int
    source: str | None
    created_at: datetime


class PlayEventRecordResponse(BaseModel):
    """Response payload for POST /playback/events."""

    recorded: bool
    reason: PlayEventRecordReason
    event: PlayEventRead | None


class RecentlyPlayedItem(BaseModel):
    """Single collapsed recently-played entry ordered by server created_at."""

    track: TrackSummary
    played_at: datetime
    played_ms: int
    source: str | None
