import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.models.user import User
from app.modules.auth.dependencies import (
    get_current_user,
    require_csrf,
    require_origin_and_referer,
)
from app.modules.catalog.repository import CatalogRepository
from app.modules.catalog.schemas import PaginatedResponse
from app.modules.library.repository import LibraryRepository
from app.modules.library.schemas import LikedTrackIdsResponse, LikedTrackItem
from app.modules.library.service import LibraryService

router = APIRouter(tags=["library"])


def get_library_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> LibraryService:
    """Build a LibraryService scoped to the current request's async DB session."""
    return LibraryService(
        db_session=session,
        library_repo=LibraryRepository(session),
        catalog_repo=CatalogRepository(session),
    )


@router.get("/me/liked-tracks", response_model=PaginatedResponse[LikedTrackItem])
async def list_liked_tracks(
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[LibraryService, Depends(get_library_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> PaginatedResponse[LikedTrackItem]:
    """Return the authenticated user's published liked tracks."""
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Pragma"] = "no-cache"
    return await service.list_liked_tracks(
        user_id=current_user.id,
        page=page,
        page_size=page_size,
    )


@router.get("/me/liked-tracks/ids", response_model=LikedTrackIdsResponse)
async def list_liked_track_ids(
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[LibraryService, Depends(get_library_service)],
) -> LikedTrackIdsResponse:
    """Return the authenticated user's published liked track UUIDs."""
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Pragma"] = "no-cache"
    return await service.list_liked_track_ids(user_id=current_user.id)


@router.put(
    "/me/liked-tracks/{track_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def like_track(
    track_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[LibraryService, Depends(get_library_service)],
) -> None:
    """Idempotently add a published track to the authenticated user's liked tracks."""
    await service.like_track(user_id=current_user.id, track_id=track_id)


@router.delete(
    "/me/liked-tracks/{track_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def unlike_track(
    track_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[LibraryService, Depends(get_library_service)],
) -> None:
    """Idempotently remove a track from the authenticated user's liked tracks."""
    await service.unlike_track(user_id=current_user.id, track_id=track_id)
