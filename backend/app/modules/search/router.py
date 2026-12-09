"""FastAPI router for PostgreSQL Full-Text Search."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.modules.search.repository import SearchRepository
from app.modules.search.schemas import SearchResponse, SearchType
from app.modules.search.service import SearchService

router = APIRouter(tags=["search"])


def get_search_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SearchService:
    """Build a SearchService scoped to the current request's async DB session."""
    return SearchService(SearchRepository(session))


@router.get(
    "/search",
    response_model=SearchResponse,
    summary="Search published tracks, albums, and artists",
)
async def search_catalog(
    service: Annotated[SearchService, Depends(get_search_service)],
    q: Annotated[str, Query(max_length=100, description="Search query string")] = "",
    type: Annotated[SearchType, Query(description="Category filter")] = "all",
    page: Annotated[int, Query(ge=1, description="1-based page number")] = 1,
    page_size: Annotated[int, Query(ge=1, le=50, description="Items per page (1-50)")] = 20,
) -> SearchResponse:
    """Search published catalog items with exact, prefix, metadata, and FTS ranking."""
    return await service.search(
        query=q,
        search_type=type,
        page=page,
        page_size=page_size,
    )
