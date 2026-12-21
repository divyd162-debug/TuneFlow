"""PostgreSQL data access for authenticated playback events."""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.catalog import Track, TrackArtist, TrackGenre
from app.models.playback import PlayEvent


class PlaybackRepository:
    """Async PostgreSQL persistence for deduplicated playback events."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def insert_play_event_idempotent(
        self,
        *,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
        idempotency_key: str,
        started_at: datetime,
        played_ms: int,
        source: str | None,
    ) -> PlayEvent | None:
        """Insert a play event with ON CONFLICT DO NOTHING; return None on key conflict."""
        stmt = (
            pg_insert(PlayEvent)
            .values(
                user_id=user_id,
                track_id=track_id,
                idempotency_key=idempotency_key,
                started_at=started_at,
                played_ms=played_ms,
                source=source,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "idempotency_key"])
            .returning(PlayEvent)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_play_event_by_idempotency_key(
        self,
        *,
        user_id: uuid.UUID,
        idempotency_key: str,
    ) -> PlayEvent | None:
        """Fetch an existing play event scoped strictly to (user_id, idempotency_key)."""
        stmt = (
            select(PlayEvent)
            .where(
                PlayEvent.user_id == user_id,
                PlayEvent.idempotency_key == idempotency_key,
            )
            .execution_options(populate_existing=True)
        )
        return await self._session.scalar(stmt)

    async def list_recently_played(
        self,
        *,
        user_id: uuid.UUID,
        page: int,
        page_size: int,
    ) -> tuple[list[PlayEvent], int]:
        """Return paginated latest play per published track ordered by created_at DESC, id DESC."""
        total_stmt = (
            select(func.count(func.distinct(PlayEvent.track_id)))
            .select_from(PlayEvent)
            .join(Track, Track.id == PlayEvent.track_id)
            .where(
                PlayEvent.user_id == user_id,
                Track.status == "published",
            )
        )
        total = int((await self._session.execute(total_stmt)).scalar_one())
        if total == 0:
            return [], 0

        ranked = (
            select(
                PlayEvent.id.label("event_id"),
                PlayEvent.created_at.label("event_created_at"),
                func.row_number()
                .over(
                    partition_by=PlayEvent.track_id,
                    order_by=(PlayEvent.created_at.desc(), PlayEvent.id.desc()),
                )
                .label("row_num"),
            )
            .join(Track, Track.id == PlayEvent.track_id)
            .where(
                PlayEvent.user_id == user_id,
                Track.status == "published",
            )
            .subquery("ranked_play_events")
        )

        stmt = (
            select(PlayEvent)
            .join(ranked, PlayEvent.id == ranked.c.event_id)
            .where(ranked.c.row_num == 1)
            .options(
                selectinload(PlayEvent.track).selectinload(Track.album),
                selectinload(PlayEvent.track)
                .selectinload(Track.artist_credits)
                .selectinload(TrackArtist.artist),
                selectinload(PlayEvent.track)
                .selectinload(Track.track_genres)
                .selectinload(TrackGenre.genre),
            )
            .order_by(ranked.c.event_created_at.desc(), ranked.c.event_id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all()), total
