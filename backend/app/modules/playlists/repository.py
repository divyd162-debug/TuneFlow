"""PostgreSQL data access for user playlists and published track memberships."""

import uuid
from typing import Any, cast

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.engine import CursorResult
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

    async def count_playlist_tracks(self, playlist_id: uuid.UUID) -> int:
        """Return total physical playlist_tracks row count regardless of track status."""
        stmt = (
            select(func.count())
            .select_from(PlaylistTrack)
            .where(PlaylistTrack.playlist_id == playlist_id)
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def get_max_track_position(self, playlist_id: uuid.UUID) -> int | None:
        """Return raw MAX(position) for playlist_id without SQL arithmetic."""
        stmt = select(func.max(PlaylistTrack.position)).where(
            PlaylistTrack.playlist_id == playlist_id
        )
        max_pos = (await self._session.execute(stmt)).scalar_one()
        return int(max_pos) if max_pos is not None else None

    async def add_playlist_track(
        self,
        *,
        playlist_id: uuid.UUID,
        track_id: uuid.UUID,
        position: int,
        added_by: uuid.UUID | None,
    ) -> PlaylistTrack:
        """Insert a playlist membership row, flush constraints, and refresh added_at."""
        membership = PlaylistTrack(
            playlist_id=playlist_id,
            track_id=track_id,
            position=position,
            added_by=added_by,
        )
        self._session.add(membership)
        await self._session.flush()
        await self._session.refresh(membership)
        return membership

    async def touch_playlist_updated_at(self, playlist_id: uuid.UUID) -> None:
        """Bump playlists.updated_at in the active transaction."""
        await self.update_playlist_fields(playlist_id=playlist_id, values={})

    async def delete_playlist_track(
        self,
        *,
        playlist_id: uuid.UUID,
        track_id: uuid.UUID,
    ) -> int:
        """Delete a membership row regardless of track status and return affected row count."""
        stmt = delete(PlaylistTrack).where(
            PlaylistTrack.playlist_id == playlist_id,
            PlaylistTrack.track_id == track_id,
        )
        result = cast(CursorResult[Any], await self._session.execute(stmt))
        return int(result.rowcount or 0)
