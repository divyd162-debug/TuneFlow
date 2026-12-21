import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.playback import PlayEvent
from app.modules.catalog.repository import CatalogRepository
from app.modules.catalog.schemas import PaginatedResponse
from app.modules.catalog.service import map_track_summary
from app.modules.media.interface import MediaStorage
from app.modules.playback.repository import PlaybackRepository
from app.modules.playback.schemas import (
    PlaybackUrlResponse,
    PlayEventCreateRequest,
    PlayEventRead,
    PlayEventRecordResponse,
    RecentlyPlayedItem,
)

SHORT_TRACK_MIN_THRESHOLD_MS = 1_000
LONG_TRACK_THRESHOLD_MS = 30_000


def _play_event_payload_matches(
    existing: PlayEvent,
    *,
    request: PlayEventCreateRequest,
    normalized_started_at: datetime,
) -> bool:
    """Return True iff all four canonical immutable fields match the stored play event."""
    return (
        existing.track_id == request.track_id
        and existing.played_ms == request.played_ms
        and existing.started_at.astimezone(UTC) == normalized_started_at
        and existing.source == request.source
    )


def compute_meaningful_play_threshold_ms(duration_ms: int) -> int:
    """Return the meaningful-play threshold in milliseconds per docs/m5-architecture.md §6.2."""
    if duration_ms <= 0:
        raise ValueError("duration_ms must be positive")
    if duration_ms < SHORT_TRACK_MIN_THRESHOLD_MS:
        return duration_ms
    return min(LONG_TRACK_THRESHOLD_MS, max(SHORT_TRACK_MIN_THRESHOLD_MS, duration_ms // 2))


class PlaybackService:
    """Application service for playback capability URLs and play-event recording."""

    def __init__(
        self,
        catalog_repo: CatalogRepository,
        storage: MediaStorage,
        url_ttl_seconds: int,
        *,
        db_session: AsyncSession | None = None,
        playback_repo: PlaybackRepository | None = None,
    ) -> None:
        self._catalog_repo = catalog_repo
        self._storage = storage
        self._url_ttl_seconds = url_ttl_seconds
        self._db = db_session
        self._playback_repo = playback_repo

    async def create_playback_url(self, track_id: uuid.UUID) -> PlaybackUrlResponse:
        """Validate track visibility & media presence, then return a signed playback URL."""
        track = await self._catalog_repo.get_published_track(track_id)
        if track is None or not track.audio_key:
            raise AppError(status.HTTP_404_NOT_FOUND, "track_not_found", "Track not found")

        media_info = await self._storage.head_object(track.audio_key)
        if media_info is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "media_not_found", "Media not found")

        url, expires_at = self._storage.create_read_url(track.audio_key, self._url_ttl_seconds)
        return PlaybackUrlResponse(
            track_id=track.id,
            url=url,
            expires_at=expires_at,
            content_type=media_info.content_type,
            duration_ms=track.duration_ms or 0,
        )

    async def record_play_event(
        self,
        *,
        user_id: uuid.UUID,
        request: PlayEventCreateRequest,
    ) -> PlayEventRecordResponse:
        """Validate track & threshold rules, then atomically record or deduplicate a play event."""
        if self._db is None or self._playback_repo is None:
            raise RuntimeError(
                "PlaybackService requires db_session and playback_repo to record play events"
            )

        track = await self._catalog_repo.get_published_track(request.track_id)
        if track is None or track.duration_ms is None or track.duration_ms <= 0:
            raise AppError(status.HTTP_404_NOT_FOUND, "track_not_found", "Track not found")

        max_played_ms = track.duration_ms * 2
        if request.played_ms < 0 or request.played_ms > max_played_ms:
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "validation_error",
                f"played_ms must be between 0 and {max_played_ms}",
            )

        normalized_started_at = request.started_at.astimezone(UTC)
        threshold_ms = compute_meaningful_play_threshold_ms(track.duration_ms)

        try:
            if request.played_ms < threshold_ms:
                existing = await self._playback_repo.get_play_event_by_idempotency_key(
                    user_id=user_id,
                    idempotency_key=request.idempotency_key,
                )
                if existing is None:
                    return PlayEventRecordResponse(
                        recorded=False,
                        reason="below_threshold",
                        event=None,
                    )
                return await self._deduplicate_or_conflict(
                    existing,
                    request=request,
                    normalized_started_at=normalized_started_at,
                )

            inserted = await self._playback_repo.insert_play_event_idempotent(
                user_id=user_id,
                track_id=request.track_id,
                idempotency_key=request.idempotency_key,
                started_at=normalized_started_at,
                played_ms=request.played_ms,
                source=request.source,
            )
            if inserted is not None:
                response = PlayEventRecordResponse(
                    recorded=True,
                    reason="recorded",
                    event=PlayEventRead.model_validate(inserted),
                )
                await self._db.commit()
                return response

            existing = await self._playback_repo.get_play_event_by_idempotency_key(
                user_id=user_id,
                idempotency_key=request.idempotency_key,
            )
            if existing is None:
                raise AppError(
                    status.HTTP_409_CONFLICT,
                    "idempotency_key_conflict",
                    "Idempotency key conflict; please retry",
                )

            return await self._deduplicate_or_conflict(
                existing,
                request=request,
                normalized_started_at=normalized_started_at,
            )
        except Exception:
            await self._db.rollback()
            raise

    async def _deduplicate_or_conflict(
        self,
        existing: PlayEvent,
        *,
        request: PlayEventCreateRequest,
        normalized_started_at: datetime,
    ) -> PlayEventRecordResponse:
        """Return deduplicated response on exact canonical match, or raise 409 conflict."""
        assert self._db is not None
        if not _play_event_payload_matches(
            existing,
            request=request,
            normalized_started_at=normalized_started_at,
        ):
            raise AppError(
                status.HTTP_409_CONFLICT,
                "idempotency_key_conflict",
                "Idempotency key already used with a different play event payload",
            )

        response = PlayEventRecordResponse(
            recorded=True,
            reason="deduplicated",
            event=PlayEventRead.model_validate(existing),
        )
        await self._db.commit()
        return response

    async def list_recently_played(
        self,
        *,
        user_id: uuid.UUID,
        page: int,
        page_size: int,
    ) -> PaginatedResponse[RecentlyPlayedItem]:
        """Return paginated latest play event per published track ordered by server created_at."""
        if self._playback_repo is None:
            raise RuntimeError("PlaybackService requires playback_repo to list recently played")

        rows, total = await self._playback_repo.list_recently_played(
            user_id=user_id,
            page=page,
            page_size=page_size,
        )
        items = [
            RecentlyPlayedItem(
                track=map_track_summary(event.track),
                played_at=event.created_at,
                played_ms=event.played_ms,
                source=event.source,
            )
            for event in rows
        ]
        return PaginatedResponse(
            items=items,
            page=page,
            page_size=page_size,
            total=total,
        )
