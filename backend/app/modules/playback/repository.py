"""PostgreSQL data access for authenticated playback events."""

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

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
