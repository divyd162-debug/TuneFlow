import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.catalog import Track, TrackArtist, TrackGenre
from app.models.library import LikedTrack


class LibraryRepository:
    """PostgreSQL data access for user liked tracks."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def like_track(self, *, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        """Idempotently record a liked track using PostgreSQL ON CONFLICT DO NOTHING."""
        stmt = (
            pg_insert(LikedTrack)
            .values(user_id=user_id, track_id=track_id)
            .on_conflict_do_nothing(index_elements=["user_id", "track_id"])
        )
        await self._session.execute(stmt)

    async def unlike_track(self, *, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        """Remove a liked track row for the user if present."""
        stmt = delete(LikedTrack).where(
            LikedTrack.user_id == user_id,
            LikedTrack.track_id == track_id,
        )
        await self._session.execute(stmt)

    async def list_liked_tracks(
        self,
        *,
        user_id: uuid.UUID,
        page: int,
        page_size: int,
    ) -> tuple[list[LikedTrack], int]:
        """Return paginated published liked tracks ordered newest-first with total count."""
        filters = (
            LikedTrack.user_id == user_id,
            Track.status == "published",
        )
        count_stmt = (
            select(func.count(LikedTrack.track_id))
            .select_from(LikedTrack)
            .join(LikedTrack.track)
            .where(*filters)
        )
        total = int((await self._session.execute(count_stmt)).scalar_one())

        stmt = (
            select(LikedTrack)
            .join(LikedTrack.track)
            .where(*filters)
            .options(
                selectinload(LikedTrack.track).selectinload(Track.album),
                selectinload(LikedTrack.track)
                .selectinload(Track.artist_credits)
                .selectinload(TrackArtist.artist),
                selectinload(LikedTrack.track)
                .selectinload(Track.track_genres)
                .selectinload(TrackGenre.genre),
            )
            .order_by(LikedTrack.created_at.desc(), LikedTrack.track_id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all()), total

    async def list_liked_track_ids(self, *, user_id: uuid.UUID) -> list[uuid.UUID]:
        """Return deterministically ordered published liked track IDs for the user."""
        stmt = (
            select(LikedTrack.track_id)
            .join(LikedTrack.track)
            .where(
                LikedTrack.user_id == user_id,
                Track.status == "published",
            )
            .order_by(LikedTrack.track_id.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
