"""Pydantic request and response schemas for playlist management."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.catalog.schemas import TrackSummary

PlaylistVisibility = Literal["private", "public"]


def _strip_text(value: object) -> object:
    if isinstance(value, str):
        return value.strip()
    return value


def _normalize_optional_description(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return value


class PlaylistCreateRequest(BaseModel):
    """Payload to create a new playlist owned by the authenticated user."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    visibility: PlaylistVisibility = "private"

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        """Strip outer whitespace from playlist name before length validation."""
        return _strip_text(value)

    @field_validator("description", mode="before")
    @classmethod
    def normalize_description(cls, value: object) -> object:
        """Normalize empty/whitespace descriptions to None and strip before max_length."""
        return _normalize_optional_description(value)


class PlaylistUpdateRequest(BaseModel):
    """Partial playlist update distinguishing omitted fields from explicit values."""

    model_config = ConfigDict(extra="forbid")

    # Non-None placeholder defaults keep name and visibility non-nullable for field validation
    # while allowing partial PATCH payloads; the service reads only model_fields_set.
    name: str = Field(default="", min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    visibility: PlaylistVisibility = "private"

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        """Strip outer whitespace from playlist name before length validation."""
        return _strip_text(value)

    @field_validator("description", mode="before")
    @classmethod
    def normalize_description(cls, value: object) -> object:
        """Normalize null/empty/whitespace descriptions to None and strip before max_length."""
        return _normalize_optional_description(value)

    @model_validator(mode="after")
    def require_non_empty_patch(self) -> "PlaylistUpdateRequest":
        """Reject empty PATCH payloads where no allowlisted fields were provided."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        return self


class PlaylistTrackAddRequest(BaseModel):
    """Payload to append a published track to a playlist."""

    model_config = ConfigDict(extra="forbid")

    track_id: uuid.UUID


class PlaylistReorderRequest(BaseModel):
    """Payload specifying the complete ordered track UUIDs for a playlist."""

    model_config = ConfigDict(extra="forbid")

    track_ids: list[uuid.UUID]

    @field_validator("track_ids")
    @classmethod
    def validate_unique_track_ids(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        """Reject duplicate track UUIDs while allowing [] for empty playlists."""
        if len(value) != len(set(value)):
            raise ValueError("track_ids must not contain duplicate track UUIDs")
        return value


class PlaylistSummary(BaseModel):
    """Playlist summary metadata with published track count and viewer ownership flag."""

    id: uuid.UUID
    owner_id: uuid.UUID
    owner_display_name: str
    name: str
    description: str | None
    visibility: PlaylistVisibility
    is_owner: bool
    track_count: int
    created_at: datetime
    updated_at: datetime


class PlaylistTrackItem(BaseModel):
    """Single published track entry inside a playlist with database position."""

    track: TrackSummary
    position: int
    added_at: datetime


class PlaylistDetail(PlaylistSummary):
    """Full playlist detail including ordered published tracks."""

    tracks: list[PlaylistTrackItem]
