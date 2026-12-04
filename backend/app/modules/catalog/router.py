import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.catalog.repository import CatalogRepository
from app.modules.catalog.schemas import (
    AlbumDetail,
    AlbumSummary,
    ArtistDetail,
    ArtistSummary,
    GenreRead,
    HomeResponse,
    PaginatedResponse,
    TrackDetail,
    TrackSummary,
)
from app.modules.catalog.service import CatalogService

router = APIRouter(tags=["catalog"])


def get_catalog_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CatalogService:
    """Build a CatalogService scoped to the current request's async DB session."""
    return CatalogService(CatalogRepository(session))


@router.get("/home", response_model=HomeResponse)
async def get_home(
    service: Annotated[CatalogService, Depends(get_catalog_service)],
) -> HomeResponse:
    return await service.get_home()


@router.get("/genres", response_model=list[GenreRead])
async def list_genres(
    service: Annotated[CatalogService, Depends(get_catalog_service)],
) -> list[GenreRead]:
    return await service.list_genres()


@router.get("/tracks", response_model=PaginatedResponse[TrackSummary])
async def list_tracks(
    service: Annotated[CatalogService, Depends(get_catalog_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
    genre: Annotated[str | None, Query(max_length=100)] = None,
) -> PaginatedResponse[TrackSummary]:
    return await service.list_tracks(page=page, page_size=page_size, genre_slug=genre)


@router.get("/tracks/{track_id}", response_model=TrackDetail)
async def get_track(
    track_id: uuid.UUID,
    service: Annotated[CatalogService, Depends(get_catalog_service)],
) -> TrackDetail:
    return await service.get_track(track_id)


@router.get("/albums", response_model=PaginatedResponse[AlbumSummary])
async def list_albums(
    service: Annotated[CatalogService, Depends(get_catalog_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> PaginatedResponse[AlbumSummary]:
    return await service.list_albums(page=page, page_size=page_size)


@router.get("/albums/{album_id}", response_model=AlbumDetail)
async def get_album(
    album_id: uuid.UUID,
    service: Annotated[CatalogService, Depends(get_catalog_service)],
) -> AlbumDetail:
    return await service.get_album(album_id)


@router.get("/artists", response_model=PaginatedResponse[ArtistSummary])
async def list_artists(
    service: Annotated[CatalogService, Depends(get_catalog_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> PaginatedResponse[ArtistSummary]:
    return await service.list_artists(page=page, page_size=page_size)


@router.get("/artists/{artist_id}", response_model=ArtistDetail)
async def get_artist(
    artist_id: uuid.UUID,
    service: Annotated[CatalogService, Depends(get_catalog_service)],
) -> ArtistDetail:
    return await service.get_artist(artist_id)
