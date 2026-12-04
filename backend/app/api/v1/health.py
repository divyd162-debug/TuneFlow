from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from app.core.database import check_database_ready
from app.core.errors import AppError

router = APIRouter(prefix="/health", tags=["health"])


class LiveResponse(BaseModel):
    """Liveness response payload."""

    status: str


class ReadyResponse(BaseModel):
    """Readiness response payload."""

    status: str
    database: str


def get_database_readiness_check() -> Callable[[], Awaitable[bool]]:
    """Provide the database readiness check callable for dependency injection."""
    return check_database_ready


@router.get("/live", response_model=LiveResponse, status_code=status.HTTP_200_OK)
async def health_live() -> LiveResponse:
    """Confirm the API process is running without touching external dependencies."""
    return LiveResponse(status="ok")


@router.get("/ready", response_model=ReadyResponse, status_code=status.HTTP_200_OK)
async def health_ready(
    readiness_check: Annotated[
        Callable[[], Awaitable[bool]], Depends(get_database_readiness_check)
    ],
) -> ReadyResponse:
    """Confirm the API can serve requests and reach PostgreSQL."""
    is_db_ready = await readiness_check()
    if not is_db_ready:
        raise AppError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            message="Service dependencies are not ready",
        )
    return ReadyResponse(status="ready", database="ok")
