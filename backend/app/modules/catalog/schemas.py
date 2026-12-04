import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class PaginatedResponse[T](BaseModel):
    """Standard paginated response wrapper."""

    items: list[T]
    page: int
    page_size: int
    total: int


class ArtistCredit(BaseModel):
    """Ordered artist credit attached to an album or track."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    credit_role: str
    artist_order: int


class GenreRead(BaseModel):
    """Genre taxonomy item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str


class AlbumRef(BaseModel):
    """Compact album reference embedded inside track responses."""

    id: uuid.UUID
    title: str
    cover_url: str | None = None


class TrackSummary(BaseModel):
    """Published track summary for lists, album tracklists, and home feed."""

    id: uuid.UUID
    title: str
    duration_ms: int
    track_number: int
    disc_number: int
    is_explicit: bool
    artwork_url: str | None = None
    album: AlbumRef
    artists: list[ArtistCredit]
    genres: list[GenreRead]


class TrackDetail(TrackSummary):
    """Published track detail including license and attribution metadata."""

    license_name: str
    license_url: str
    attribution: str
    created_at: datetime


class AlbumSummary(BaseModel):
    """Published album summary."""

    id: uuid.UUID
    title: str
    album_type: str
    release_date: date | None
    cover_url: str | None = None
    artists: list[ArtistCredit]


class AlbumDetail(AlbumSummary):
    """Published album detail with ordered published tracks."""

    tracks: list[TrackSummary]


class ArtistSummary(BaseModel):
    """Published artist summary."""

    id: uuid.UUID
    name: str
    image_url: str | None = None


class ArtistDetail(ArtistSummary):
    """Published artist detail with published albums and tracks."""

    bio: str | None
    albums: list[AlbumSummary]
    tracks: list[TrackSummary]


class HomeResponse(BaseModel):
    """Public home page catalog payload."""

    featured_albums: list[AlbumSummary]
    recent_tracks: list[TrackSummary]
    genres: list[GenreRead]
