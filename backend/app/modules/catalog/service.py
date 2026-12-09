import uuid

from fastapi import status

from app.core.errors import AppError
from app.models.catalog import Album, Artist, Genre, Track
from app.modules.catalog.repository import CatalogRepository
from app.modules.catalog.schemas import (
    AlbumDetail,
    AlbumRef,
    AlbumSummary,
    ArtistCredit,
    ArtistDetail,
    ArtistSummary,
    GenreRead,
    HomeResponse,
    PaginatedResponse,
    TrackDetail,
    TrackSummary,
)


def _map_album_summary(album: Album) -> AlbumSummary:
    credits = [
        ArtistCredit(
            id=credit.artist.id,
            name=credit.artist.name,
            credit_role=credit.credit_role,
            artist_order=credit.artist_order,
        )
        for credit in sorted(album.artist_credits, key=lambda c: c.artist_order)
    ]
    return AlbumSummary(
        id=album.id,
        title=album.title,
        album_type=album.album_type,
        release_date=album.release_date,
        cover_url=None,  # Media delivery lands in M2/M6.
        artists=credits,
    )


def _map_track_summary(track: Track) -> TrackSummary:
    credits = [
        ArtistCredit(
            id=credit.artist.id,
            name=credit.artist.name,
            credit_role=credit.credit_role,
            artist_order=credit.artist_order,
        )
        for credit in sorted(track.artist_credits, key=lambda c: c.artist_order)
    ]
    genres = [
        GenreRead(id=tg.genre.id, name=tg.genre.name, slug=tg.genre.slug)
        for tg in sorted(track.track_genres, key=lambda item: item.genre.name)
    ]
    return TrackSummary(
        id=track.id,
        title=track.title,
        duration_ms=track.duration_ms or 0,
        track_number=track.track_number,
        disc_number=track.disc_number,
        is_explicit=track.is_explicit,
        artwork_url=None,  # Media delivery lands in M2/M6.
        album=AlbumRef(
            id=track.album.id,
            title=track.album.title,
            cover_url=None,
        ),
        artists=credits,
        genres=genres,
    )


def _map_track_detail(track: Track) -> TrackDetail:
    summary = _map_track_summary(track)
    return TrackDetail(
        **summary.model_dump(),
        license_name=track.license_name or "",
        license_url=track.license_url or "",
        attribution=track.attribution or "",
        created_at=track.created_at,
    )


def _map_artist_summary(artist: Artist) -> ArtistSummary:
    return ArtistSummary(
        id=artist.id,
        name=artist.name,
        image_url=None,  # Media delivery lands in M2/M6.
    )


map_album_summary = _map_album_summary
map_track_summary = _map_track_summary
map_artist_summary = _map_artist_summary


class CatalogService:
    """Application service for public catalog browsing."""

    def __init__(self, repo: CatalogRepository) -> None:
        self._repo = repo

    async def get_home(self) -> HomeResponse:
        albums, _ = await self._repo.list_published_albums(page=1, page_size=8)
        tracks, _ = await self._repo.list_published_tracks(page=1, page_size=12)
        genres: list[Genre] = await self._repo.list_genres()
        return HomeResponse(
            featured_albums=[_map_album_summary(a) for a in albums],
            recent_tracks=[_map_track_summary(t) for t in tracks],
            genres=[GenreRead.model_validate(g) for g in genres],
        )

    async def list_genres(self) -> list[GenreRead]:
        genres = await self._repo.list_genres()
        return [GenreRead.model_validate(g) for g in genres]

    async def list_tracks(
        self, *, page: int, page_size: int, genre_slug: str | None = None
    ) -> PaginatedResponse[TrackSummary]:
        tracks, total = await self._repo.list_published_tracks(
            page=page, page_size=page_size, genre_slug=genre_slug
        )
        return PaginatedResponse[TrackSummary](
            items=[_map_track_summary(t) for t in tracks],
            page=page,
            page_size=page_size,
            total=total,
        )

    async def get_track(self, track_id: uuid.UUID) -> TrackDetail:
        track = await self._repo.get_published_track(track_id)
        if track is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "track_not_found", "Track not found")
        return _map_track_detail(track)

    async def list_albums(self, *, page: int, page_size: int) -> PaginatedResponse[AlbumSummary]:
        albums, total = await self._repo.list_published_albums(page=page, page_size=page_size)
        return PaginatedResponse[AlbumSummary](
            items=[_map_album_summary(a) for a in albums],
            page=page,
            page_size=page_size,
            total=total,
        )

    async def get_album(self, album_id: uuid.UUID) -> AlbumDetail:
        found = await self._repo.get_published_album(album_id)
        if found is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "album_not_found", "Album not found")
        album, tracks = found
        summary = _map_album_summary(album)
        return AlbumDetail(
            **summary.model_dump(),
            tracks=[_map_track_summary(t) for t in tracks],
        )

    async def list_artists(self, *, page: int, page_size: int) -> PaginatedResponse[ArtistSummary]:
        artists, total = await self._repo.list_published_artists(page=page, page_size=page_size)
        return PaginatedResponse[ArtistSummary](
            items=[_map_artist_summary(a) for a in artists],
            page=page,
            page_size=page_size,
            total=total,
        )

    async def get_artist(self, artist_id: uuid.UUID) -> ArtistDetail:
        found = await self._repo.get_published_artist(artist_id)
        if found is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "artist_not_found", "Artist not found")
        artist, albums, tracks = found
        summary = _map_artist_summary(artist)
        return ArtistDetail(
            **summary.model_dump(),
            bio=artist.bio,
            albums=[_map_album_summary(a) for a in albums],
            tracks=[_map_track_summary(t) for t in tracks],
        )
