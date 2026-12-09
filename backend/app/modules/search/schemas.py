"""Pydantic response schemas for PostgreSQL Full-Text Search."""

from typing import Literal

from pydantic import BaseModel

from app.modules.catalog.schemas import (
    AlbumSummary,
    ArtistSummary,
    PaginatedResponse,
    TrackSummary,
)

SearchType = Literal["all", "tracks", "albums", "artists"]


class SearchResponse(BaseModel):
    """Categorized and paginated search results across published catalog entities."""

    query: str
    type: SearchType
    tracks: PaginatedResponse[TrackSummary]
    albums: PaginatedResponse[AlbumSummary]
    artists: PaginatedResponse[ArtistSummary]
