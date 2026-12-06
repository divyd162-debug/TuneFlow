import uuid

from fastapi import status

from app.core.errors import AppError
from app.modules.catalog.repository import CatalogRepository
from app.modules.media.interface import MediaStorage
from app.modules.playback.schemas import PlaybackUrlResponse


class PlaybackService:
    """Application service for issuing time-limited playback capability URLs."""

    def __init__(
        self,
        catalog_repo: CatalogRepository,
        storage: MediaStorage,
        url_ttl_seconds: int,
    ) -> None:
        self._catalog_repo = catalog_repo
        self._storage = storage
        self._url_ttl_seconds = url_ttl_seconds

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
