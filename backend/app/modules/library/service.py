import uuid

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.modules.catalog.repository import CatalogRepository
from app.modules.catalog.schemas import PaginatedResponse
from app.modules.catalog.service import map_track_summary
from app.modules.library.repository import LibraryRepository
from app.modules.library.schemas import LikedTrackIdsResponse, LikedTrackItem


class LibraryService:
    """Application service for personal liked-tracks management."""

    def __init__(
        self,
        db_session: AsyncSession,
        library_repo: LibraryRepository,
        catalog_repo: CatalogRepository,
    ) -> None:
        self._db = db_session
        self._library = library_repo
        self._catalog = catalog_repo

    async def like_track(self, *, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        """Idempotently like a published track, rejecting missing/draft/archived tracks."""
        track = await self._catalog.get_published_track(track_id)
        if track is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "track_not_found", "Track not found")

        try:
            await self._library.like_track(user_id=user_id, track_id=track_id)
            await self._db.commit()
        except Exception:
            await self._db.rollback()
            raise

    async def unlike_track(self, *, user_id: uuid.UUID, track_id: uuid.UUID) -> None:
        """Idempotently remove a liked track regardless of current track publication status."""
        try:
            await self._library.unlike_track(user_id=user_id, track_id=track_id)
            await self._db.commit()
        except Exception:
            await self._db.rollback()
            raise

    async def list_liked_tracks(
        self,
        *,
        user_id: uuid.UUID,
        page: int,
        page_size: int,
    ) -> PaginatedResponse[LikedTrackItem]:
        """Return paginated published liked tracks ordered most recently liked first."""
        rows, total = await self._library.list_liked_tracks(
            user_id=user_id,
            page=page,
            page_size=page_size,
        )
        items = [
            LikedTrackItem(
                track=map_track_summary(row.track),
                liked_at=row.created_at,
            )
            for row in rows
        ]
        return PaginatedResponse(
            items=items,
            page=page,
            page_size=page_size,
            total=total,
        )

    async def list_liked_track_ids(self, *, user_id: uuid.UUID) -> LikedTrackIdsResponse:
        """Return deterministically ordered published liked track UUIDs."""
        track_ids = await self._library.list_liked_track_ids(user_id=user_id)
        return LikedTrackIdsResponse(track_ids=track_ids)
