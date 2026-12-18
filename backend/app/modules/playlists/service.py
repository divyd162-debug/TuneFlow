"""Application service for playlist CRUD, visibility rules, and quota enforcement."""

import uuid

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.models.playlist import Playlist, PlaylistTrack
from app.modules.catalog.schemas import PaginatedResponse
from app.modules.catalog.service import map_track_summary
from app.modules.playlists.repository import PlaylistsRepository
from app.modules.playlists.schemas import (
    PlaylistCreateRequest,
    PlaylistDetail,
    PlaylistSummary,
    PlaylistTrackItem,
    PlaylistUpdateRequest,
    PlaylistVisibility,
)


def _as_visibility(raw_visibility: str) -> PlaylistVisibility:
    if raw_visibility == "public":
        return "public"
    if raw_visibility == "private":
        return "private"
    raise ValueError(f"Unsupported playlist visibility: {raw_visibility!r}")


def _authorize_read(
    playlist: Playlist | None,
    viewer_id: uuid.UUID | None,
) -> tuple[Playlist, bool]:
    """Enforce non-disclosing private playlist read rules and compute viewer ownership."""
    if playlist is None or (playlist.visibility == "private" and viewer_id != playlist.owner_id):
        raise AppError(status.HTTP_404_NOT_FOUND, "playlist_not_found", "Playlist not found")
    is_owner = viewer_id is not None and playlist.owner_id == viewer_id
    return playlist, is_owner


def _authorize_write(playlist: Playlist | None, actor_id: uuid.UUID) -> Playlist:
    """Enforce owner-only playlist mutation rules (404 private/missing, 403 public)."""
    if playlist is None or (playlist.visibility == "private" and playlist.owner_id != actor_id):
        raise AppError(status.HTTP_404_NOT_FOUND, "playlist_not_found", "Playlist not found")
    if playlist.owner_id != actor_id:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "playlist_forbidden",
            "You do not have permission to modify this playlist",
        )
    return playlist


def _build_playlist_summary(
    playlist: Playlist,
    *,
    owner_display_name: str,
    is_owner: bool,
    track_count: int,
) -> PlaylistSummary:
    return PlaylistSummary(
        id=playlist.id,
        owner_id=playlist.owner_id,
        owner_display_name=owner_display_name,
        name=playlist.name,
        description=playlist.description,
        visibility=_as_visibility(playlist.visibility),
        is_owner=is_owner,
        track_count=track_count,
        created_at=playlist.created_at,
        updated_at=playlist.updated_at,
    )


def _build_playlist_detail(
    playlist: Playlist,
    *,
    owner_display_name: str,
    is_owner: bool,
    tracks: list[PlaylistTrack],
) -> PlaylistDetail:
    items = [
        PlaylistTrackItem(
            track=map_track_summary(pt.track),
            position=pt.position,
            added_at=pt.added_at,
        )
        for pt in tracks
    ]
    return PlaylistDetail(
        id=playlist.id,
        owner_id=playlist.owner_id,
        owner_display_name=owner_display_name,
        name=playlist.name,
        description=playlist.description,
        visibility=_as_visibility(playlist.visibility),
        is_owner=is_owner,
        track_count=len(items),
        created_at=playlist.created_at,
        updated_at=playlist.updated_at,
        tracks=items,
    )


class PlaylistsService:
    """Domain service for playlist creation, listing, detail reads, updates, and deletion."""

    def __init__(
        self,
        db_session: AsyncSession,
        playlists_repo: PlaylistsRepository,
        settings: Settings,
    ) -> None:
        self._db = db_session
        self._playlists = playlists_repo
        self._settings = settings

    async def create_playlist(
        self,
        *,
        owner_id: uuid.UUID,
        request: PlaylistCreateRequest,
    ) -> PlaylistDetail:
        """Create a playlist for owner_id after locking the user row for quota enforcement."""
        try:
            owner = await self._playlists.lock_owner_for_create(owner_id)
            if owner is None:
                raise AppError(status.HTTP_404_NOT_FOUND, "user_not_found", "User not found")

            owner_display_name = owner.display_name
            existing_count = await self._playlists.count_owned_playlists(owner_id=owner_id)
            if existing_count >= self._settings.max_playlists_per_user:
                raise AppError(
                    status.HTTP_409_CONFLICT,
                    "playlist_limit_exceeded",
                    f"Maximum of {self._settings.max_playlists_per_user} playlists reached",
                )

            playlist = await self._playlists.create_playlist(
                owner_id=owner_id,
                name=request.name,
                description=request.description,
                visibility=request.visibility,
            )
            detail = _build_playlist_detail(
                playlist,
                owner_display_name=owner_display_name,
                is_owner=True,
                tracks=[],
            )
            await self._db.commit()
            return detail
        except Exception:
            await self._db.rollback()
            raise

    async def list_owned_playlists(
        self,
        *,
        owner_id: uuid.UUID,
        owner_display_name: str,
        page: int,
        page_size: int,
    ) -> PaginatedResponse[PlaylistSummary]:
        """Return paginated playlists owned by owner_id with published track counts."""
        rows, total = await self._playlists.list_owned_playlists(
            owner_id=owner_id,
            page=page,
            page_size=page_size,
        )
        items = [
            _build_playlist_summary(
                playlist,
                owner_display_name=owner_display_name,
                is_owner=True,
                track_count=track_count,
            )
            for playlist, track_count in rows
        ]
        return PaginatedResponse(
            items=items,
            page=page,
            page_size=page_size,
            total=total,
        )

    async def get_playlist(
        self,
        *,
        playlist_id: uuid.UUID,
        viewer_id: uuid.UUID | None,
    ) -> PlaylistDetail:
        """Return playlist metadata and ordered published tracks when authorized for viewer."""
        playlist = await self._playlists.get_playlist_with_owner(playlist_id)
        authorized_playlist, is_owner = _authorize_read(playlist, viewer_id)
        tracks = await self._playlists.list_published_playlist_tracks(playlist_id)
        return _build_playlist_detail(
            authorized_playlist,
            owner_display_name=authorized_playlist.owner.display_name,
            is_owner=is_owner,
            tracks=tracks,
        )

    async def update_playlist(
        self,
        *,
        playlist_id: uuid.UUID,
        actor_id: uuid.UUID,
        request: PlaylistUpdateRequest,
    ) -> PlaylistDetail:
        """Update allowlisted metadata fields present in request.model_fields_set."""
        try:
            locked = await self._playlists.lock_playlist(playlist_id)
            _authorize_write(locked, actor_id)

            values: dict[str, object] = {}
            if "name" in request.model_fields_set:
                values["name"] = request.name
            if "description" in request.model_fields_set:
                values["description"] = request.description
            if "visibility" in request.model_fields_set:
                values["visibility"] = request.visibility

            await self._playlists.update_playlist_fields(
                playlist_id=playlist_id,
                values=values,
            )
            refreshed = await self._playlists.get_playlist_with_owner(playlist_id)
            if refreshed is None:
                raise AppError(
                    status.HTTP_404_NOT_FOUND,
                    "playlist_not_found",
                    "Playlist not found",
                )
            tracks = await self._playlists.list_published_playlist_tracks(playlist_id)
            detail = _build_playlist_detail(
                refreshed,
                owner_display_name=refreshed.owner.display_name,
                is_owner=True,
                tracks=tracks,
            )
            await self._db.commit()
            return detail
        except Exception:
            await self._db.rollback()
            raise

    async def delete_playlist(
        self,
        *,
        playlist_id: uuid.UUID,
        actor_id: uuid.UUID,
    ) -> None:
        """Delete an owned playlist and cascade its memberships via PostgreSQL FK."""
        try:
            locked = await self._playlists.lock_playlist(playlist_id)
            _authorize_write(locked, actor_id)
            await self._playlists.delete_playlist(playlist_id)
            await self._db.commit()
        except Exception:
            await self._db.rollback()
            raise
