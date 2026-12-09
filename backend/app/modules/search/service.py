"""Application service for public catalog Full-Text Search."""

from app.modules.catalog.schemas import (
    AlbumSummary,
    ArtistSummary,
    PaginatedResponse,
    TrackSummary,
)
from app.modules.catalog.service import (
    map_album_summary,
    map_artist_summary,
    map_track_summary,
)
from app.modules.search.query import parse_search_query
from app.modules.search.repository import SearchRepository
from app.modules.search.schemas import SearchResponse, SearchType


def _empty_bucket[T](*, page: int = 1, page_size: int) -> PaginatedResponse[T]:
    return PaginatedResponse[T](items=[], page=page, page_size=page_size, total=0)


class SearchService:
    """Orchestrates query parsing, short-circuiting, repository search, and DTO mapping."""

    def __init__(self, repo: SearchRepository) -> None:
        self._repo = repo

    async def search(
        self,
        *,
        query: str,
        search_type: SearchType,
        page: int,
        page_size: int,
    ) -> SearchResponse:
        parsed = parse_search_query(query)
        if parsed.is_empty:
            return SearchResponse(
                query=parsed.normalized,
                type=search_type,
                tracks=_empty_bucket(
                    page=page if search_type in ("all", "tracks") else 1,
                    page_size=page_size,
                ),
                albums=_empty_bucket(
                    page=page if search_type in ("all", "albums") else 1,
                    page_size=page_size,
                ),
                artists=_empty_bucket(
                    page=page if search_type in ("all", "artists") else 1,
                    page_size=page_size,
                ),
            )

        tracks_bucket: PaginatedResponse[TrackSummary]
        if search_type in ("all", "tracks"):
            tracks, total_tracks = await self._repo.search_tracks(
                parsed=parsed, page=page, page_size=page_size
            )
            tracks_bucket = PaginatedResponse[TrackSummary](
                items=[map_track_summary(t) for t in tracks],
                page=page,
                page_size=page_size,
                total=total_tracks,
            )
        else:
            tracks_bucket = _empty_bucket(page=1, page_size=page_size)

        albums_bucket: PaginatedResponse[AlbumSummary]
        if search_type in ("all", "albums"):
            albums, total_albums = await self._repo.search_albums(
                parsed=parsed, page=page, page_size=page_size
            )
            albums_bucket = PaginatedResponse[AlbumSummary](
                items=[map_album_summary(a) for a in albums],
                page=page,
                page_size=page_size,
                total=total_albums,
            )
        else:
            albums_bucket = _empty_bucket(page=1, page_size=page_size)

        artists_bucket: PaginatedResponse[ArtistSummary]
        if search_type in ("all", "artists"):
            artists, total_artists = await self._repo.search_artists(
                parsed=parsed, page=page, page_size=page_size
            )
            artists_bucket = PaginatedResponse[ArtistSummary](
                items=[map_artist_summary(a) for a in artists],
                page=page,
                page_size=page_size,
                total=total_artists,
            )
        else:
            artists_bucket = _empty_bucket(page=1, page_size=page_size)

        return SearchResponse(
            query=parsed.normalized,
            type=search_type,
            tracks=tracks_bucket,
            albums=albums_bucket,
            artists=artists_bucket,
        )
