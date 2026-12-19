"""FastAPI routes for playlist CRUD, visibility, membership, and track reordering."""

import uuid
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.errors import AppError
from app.models.user import User
from app.modules.auth.dependencies import (
    get_current_user,
    get_optional_auth_context,
    require_csrf,
    require_origin_and_referer,
)
from app.modules.auth.service import AuthContext
from app.modules.catalog.repository import CatalogRepository
from app.modules.catalog.schemas import PaginatedResponse
from app.modules.playlists.repository import PlaylistsRepository
from app.modules.playlists.schemas import (
    PlaylistCreateRequest,
    PlaylistDetail,
    PlaylistReorderRequest,
    PlaylistSummary,
    PlaylistTrackAddRequest,
    PlaylistTrackItem,
    PlaylistUpdateRequest,
)
from app.modules.playlists.service import PlaylistsService

router = APIRouter(tags=["playlists"])

_NO_STORE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Pragma": "no-cache",
}


def get_playlists_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PlaylistsService:
    """Build a PlaylistsService scoped to the current request's async DB session."""
    return PlaylistsService(
        db_session=session,
        playlists_repo=PlaylistsRepository(session),
        catalog_repo=CatalogRepository(session),
        settings=get_settings(),
    )


@router.post(
    "/playlists",
    status_code=status.HTTP_201_CREATED,
    response_model=PlaylistDetail,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def create_playlist(
    payload: PlaylistCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaylistsService, Depends(get_playlists_service)],
) -> PlaylistDetail:
    """Create a new playlist owned by the authenticated user."""
    return await service.create_playlist(
        owner_id=current_user.id,
        request=payload,
    )


@router.get("/me/playlists", response_model=PaginatedResponse[PlaylistSummary])
async def list_owned_playlists(
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaylistsService, Depends(get_playlists_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> PaginatedResponse[PlaylistSummary]:
    """Return paginated playlists owned by the authenticated user."""
    result = await service.list_owned_playlists(
        owner_id=current_user.id,
        owner_display_name=current_user.display_name,
        page=page,
        page_size=page_size,
    )
    response.headers.update(_NO_STORE_HEADERS)
    return result


@router.get("/playlists/{playlist_id}", response_model=PlaylistDetail)
async def get_playlist(
    playlist_id: uuid.UUID,
    response: Response,
    auth_ctx: Annotated[AuthContext | None, Depends(get_optional_auth_context)],
    service: Annotated[PlaylistsService, Depends(get_playlists_service)],
) -> PlaylistDetail:
    """Return playlist details for public playlists or the owner of a private playlist."""
    viewer_id = auth_ctx.user.id if auth_ctx is not None else None
    try:
        detail = await service.get_playlist(
            playlist_id=playlist_id,
            viewer_id=viewer_id,
        )
    except AppError as exc:
        merged_headers = dict(exc.headers) if exc.headers else {}
        merged_headers.update(_NO_STORE_HEADERS)
        exc.headers = merged_headers
        raise
    response.headers.update(_NO_STORE_HEADERS)
    return detail


@router.patch(
    "/playlists/{playlist_id}",
    response_model=PlaylistDetail,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def update_playlist(
    playlist_id: uuid.UUID,
    payload: PlaylistUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaylistsService, Depends(get_playlists_service)],
) -> PlaylistDetail:
    """Update allowlisted metadata fields on an owned playlist."""
    return await service.update_playlist(
        playlist_id=playlist_id,
        actor_id=current_user.id,
        request=payload,
    )


@router.delete(
    "/playlists/{playlist_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def delete_playlist(
    playlist_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaylistsService, Depends(get_playlists_service)],
) -> None:
    """Delete an owned playlist and cascade its track memberships."""
    await service.delete_playlist(
        playlist_id=playlist_id,
        actor_id=current_user.id,
    )


@router.post(
    "/playlists/{playlist_id}/tracks",
    status_code=status.HTTP_201_CREATED,
    response_model=PlaylistTrackItem,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def add_track_to_playlist(
    playlist_id: uuid.UUID,
    payload: PlaylistTrackAddRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaylistsService, Depends(get_playlists_service)],
) -> PlaylistTrackItem:
    """Append a published track to an owned playlist."""
    return await service.add_track_to_playlist(
        playlist_id=playlist_id,
        actor_id=current_user.id,
        track_id=payload.track_id,
    )


# Declared before DELETE /playlists/{playlist_id}/tracks/{track_id} so unsupported
# methods targeting /tracks/order do not treat "order" as a track_id UUID (422).
@router.put(
    "/playlists/{playlist_id}/tracks/order",
    response_model=PlaylistDetail,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def reorder_playlist_tracks(
    playlist_id: uuid.UUID,
    payload: PlaylistReorderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaylistsService, Depends(get_playlists_service)],
) -> PlaylistDetail:
    """Atomically reorder published tracks in an owned playlist."""
    return await service.reorder_playlist_tracks(
        playlist_id=playlist_id,
        actor_id=current_user.id,
        request=payload,
    )


# Starlette continues past Match.PARTIAL on PUT /tracks/order and would otherwise
# match DELETE /tracks/{track_id} with track_id="order" (403/422 instead of 405).
@router.delete(
    "/playlists/{playlist_id}/tracks/order",
    response_model=None,
    include_in_schema=False,
)
async def reject_delete_playlist_order(playlist_id: str) -> NoReturn:
    """Return 405 Method Not Allowed for DELETE requests targeting /tracks/order."""
    del playlist_id
    raise AppError(
        status.HTTP_405_METHOD_NOT_ALLOWED,
        "http_405",
        "Method Not Allowed",
        headers={"Allow": "PUT"},
    )


@router.delete(
    "/playlists/{playlist_id}/tracks/{track_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def remove_track_from_playlist(
    playlist_id: uuid.UUID,
    track_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaylistsService, Depends(get_playlists_service)],
) -> None:
    """Idempotently remove a track membership from an owned playlist."""
    await service.remove_track_from_playlist(
        playlist_id=playlist_id,
        actor_id=current_user.id,
        track_id=track_id,
    )
