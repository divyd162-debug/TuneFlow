import uuid

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.catalog import (
    Album,
    AlbumArtist,
    Artist,
    Genre,
    Track,
    TrackArtist,
    TrackGenre,
)


def album_has_published_track() -> ColumnElement[bool]:
    """Return an EXISTS clause ensuring an album has at least one published track."""
    return exists(
        select(Track.id).where(
            Track.album_id == Album.id,
            Track.status == "published",
        )
    )


def artist_has_published_track() -> ColumnElement[bool]:
    """Return an EXISTS clause ensuring an artist is credited on >= 1 published track."""
    via_track = exists(
        select(TrackArtist.track_id)
        .join(Track, Track.id == TrackArtist.track_id)
        .where(
            TrackArtist.artist_id == Artist.id,
            Track.status == "published",
        )
    )
    via_album = exists(
        select(AlbumArtist.album_id)
        .join(Track, Track.album_id == AlbumArtist.album_id)
        .where(
            AlbumArtist.artist_id == Artist.id,
            Track.status == "published",
        )
    )
    return or_(via_track, via_album)


_album_has_published_track = album_has_published_track
_artist_has_published_track = artist_has_published_track


class CatalogRepository:
    """Read-only database queries for the public published music catalog."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_genres(self) -> list[Genre]:
        stmt = select(Genre).order_by(Genre.name.asc())
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_published_tracks(
        self,
        *,
        page: int,
        page_size: int,
        genre_slug: str | None = None,
    ) -> tuple[list[Track], int]:
        base_filter = [Track.status == "published"]
        if genre_slug:
            base_filter.append(
                exists(
                    select(TrackGenre.track_id)
                    .join(Genre, Genre.id == TrackGenre.genre_id)
                    .where(TrackGenre.track_id == Track.id, Genre.slug == genre_slug)
                )
            )

        count_stmt = select(func.count(Track.id)).where(*base_filter)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Track)
            .where(*base_filter)
            .options(
                selectinload(Track.album),
                selectinload(Track.artist_credits).selectinload(TrackArtist.artist),
                selectinload(Track.track_genres).selectinload(TrackGenre.genre),
            )
            .order_by(Track.created_at.desc(), Track.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all()), total

    async def get_published_track(self, track_id: uuid.UUID) -> Track | None:
        stmt = (
            select(Track)
            .where(Track.id == track_id, Track.status == "published")
            .options(
                selectinload(Track.album),
                selectinload(Track.artist_credits).selectinload(TrackArtist.artist),
                selectinload(Track.track_genres).selectinload(TrackGenre.genre),
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_published_albums(self, *, page: int, page_size: int) -> tuple[list[Album], int]:
        published_filter = _album_has_published_track()
        count_stmt = select(func.count(Album.id)).where(published_filter)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Album)
            .where(published_filter)
            .options(
                selectinload(Album.artist_credits).selectinload(AlbumArtist.artist),
            )
            .order_by(Album.release_date.desc().nulls_last(), Album.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all()), total

    async def get_published_album(self, album_id: uuid.UUID) -> tuple[Album, list[Track]] | None:
        album_stmt = (
            select(Album)
            .where(Album.id == album_id, _album_has_published_track())
            .options(
                selectinload(Album.artist_credits).selectinload(AlbumArtist.artist),
            )
        )
        album = (await self._session.execute(album_stmt)).scalar_one_or_none()
        if album is None:
            return None

        tracks_stmt = (
            select(Track)
            .where(Track.album_id == album_id, Track.status == "published")
            .options(
                selectinload(Track.album),
                selectinload(Track.artist_credits).selectinload(TrackArtist.artist),
                selectinload(Track.track_genres).selectinload(TrackGenre.genre),
            )
            .order_by(Track.disc_number.asc(), Track.track_number.asc())
        )
        tracks = list((await self._session.execute(tracks_stmt)).scalars().all())
        return album, tracks

    async def list_published_artists(
        self, *, page: int, page_size: int
    ) -> tuple[list[Artist], int]:
        published_filter = _artist_has_published_track()
        count_stmt = select(func.count(Artist.id)).where(published_filter)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Artist)
            .where(published_filter)
            .order_by(Artist.name.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all()), total

    async def get_published_artist(
        self, artist_id: uuid.UUID
    ) -> tuple[Artist, list[Album], list[Track]] | None:
        artist_stmt = select(Artist).where(
            Artist.id == artist_id,
            _artist_has_published_track(),
        )
        artist = (await self._session.execute(artist_stmt)).scalar_one_or_none()
        if artist is None:
            return None

        albums_stmt = (
            select(Album)
            .join(AlbumArtist, AlbumArtist.album_id == Album.id)
            .where(AlbumArtist.artist_id == artist_id, _album_has_published_track())
            .options(
                selectinload(Album.artist_credits).selectinload(AlbumArtist.artist),
            )
            .order_by(Album.release_date.desc().nulls_last(), Album.title.asc())
        )
        albums = list((await self._session.execute(albums_stmt)).scalars().all())

        tracks_stmt = (
            select(Track)
            .join(TrackArtist, TrackArtist.track_id == Track.id)
            .where(TrackArtist.artist_id == artist_id, Track.status == "published")
            .options(
                selectinload(Track.album),
                selectinload(Track.artist_credits).selectinload(TrackArtist.artist),
                selectinload(Track.track_genres).selectinload(TrackGenre.genre),
            )
            .order_by(Track.created_at.desc(), Track.title.asc())
        )
        tracks = list((await self._session.execute(tracks_stmt)).scalars().all())
        return artist, albums, tracks
