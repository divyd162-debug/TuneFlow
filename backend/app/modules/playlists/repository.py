"""PostgreSQL data access for user playlists and published track memberships."""

import uuid

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.catalog import Track, TrackArtist, TrackGenre
from app.models.playlist import Playlist, PlaylistTrack
from app.models.user import User


class PlaylistsRepository:
    """Async PostgreSQL persistence for playlists and ordered track memberships."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_owner_for_create(self, user_id: uuid.UUID) -> User | None:
        """Acquire a FOR UPDATE row lock on the owning user prior to quota enforcement."""
        stmt = (
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._session.scalar(stmt)

    async def count_owned_playlists(self, *, owner_id: uuid.UUID) -> int:
        """Return total number of playlists owned by owner_id."""
        stmt = select(func.count(Playlist.id)).where(Playlist.owner_id == owner_id)
        return int((await self._session.execute(stmt)).scalar_one())

    async def create_playlist(
        self,
        *,
        owner_id: uuid.UUID,
        name: str,
        description: str | None,
        visibility: str,
    ) -> Playlist:
        """Insert a new playlist row and flush to populate server-generated timestamps."""
        playlist = Playlist(
            owner_id=owner_id,
            name=name,
            description=description,
            visibility=visibility,
        )
        self._session.add(playlist)
        await self._session.flush()
        await self._session.refresh(playlist)
        return playlist

    async def list_owned_playlists(
        self,
        *,
        owner_id: uuid.UUID,
        page: int,
        page_size: int,
    ) -> tuple[list[tuple[Playlist, int]], int]:
        """Return paginated owned playlists with published track counts ordered newest-first."""
        count_stmt = select(func.count(Playlist.id)).where(Playlist.owner_id == owner_id)
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Playlist, func.count(Track.id))
            .outerjoin(PlaylistTrack, PlaylistTrack.playlist_id == Playlist.id)
            .outerjoin(
                Track,
                and_(Track.id == PlaylistTrack.track_id, Track.status == "published"),
            )
            .where(Playlist.owner_id == owner_id)
            .group_by(Playlist.id)
            .order_by(Playlist.updated_at.desc(), Playlist.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .execution_options(populate_existing=True)
        )
        rows = (await self._session.execute(stmt)).all()
        return [(playlist, int(track_count)) for playlist, track_count in rows], total

    async def get_playlist_with_owner(self, playlist_id: uuid.UUID) -> Playlist | None:
        """Load a playlist and its owner eagerly by primary key."""
        stmt = (
            select(Playlist)
            .where(Playlist.id == playlist_id)
            .options(selectinload(Playlist.owner))
            .execution_options(populate_existing=True)
        )
        return await self._session.scalar(stmt)

    async def list_published_playlist_tracks(self, playlist_id: uuid.UUID) -> list[PlaylistTrack]:
        """Load published playlist memberships ordered by database position ascending."""
        stmt = (
            select(PlaylistTrack)
            .join(PlaylistTrack.track)
            .where(
                PlaylistTrack.playlist_id == playlist_id,
                Track.status == "published",
            )
            .options(
                selectinload(PlaylistTrack.track).selectinload(Track.album),
                selectinload(PlaylistTrack.track)
                .selectinload(Track.artist_credits)
                .selectinload(TrackArtist.artist),
                selectinload(PlaylistTrack.track)
                .selectinload(Track.track_genres)
                .selectinload(TrackGenre.genre),
            )
            .order_by(PlaylistTrack.position.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def lock_playlist(self, playlist_id: uuid.UUID) -> Playlist | None:
        """Acquire a FOR UPDATE lock on the target playlist row without loading tracks."""
        stmt = (
            select(Playlist)
            .where(Playlist.id == playlist_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._session.scalar(stmt)

    async def update_playlist_fields(
        self,
        *,
        playlist_id: uuid.UUID,
        values: dict[str, object],
    ) -> None:
        """Apply partial field updates and explicitly bump playlists.updated_at."""
        stmt = (
            update(Playlist)
            .where(Playlist.id == playlist_id)
            .values(**values, updated_at=func.now())
        )
        await self._session.execute(stmt)

    async def delete_playlist(self, playlist_id: uuid.UUID) -> None:
        """Delete a playlist row, letting PostgreSQL ON DELETE CASCADE remove memberships."""
        stmt = delete(Playlist).where(Playlist.id == playlist_id)
        await self._session.execute(stmt)
