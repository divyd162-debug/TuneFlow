from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.models.user import User
from app.modules.auth.dependencies import (
    get_current_user,
    require_csrf,
    require_origin_and_referer,
)
from app.modules.users.schemas import UserProfileResponse, UserProfileUpdateRequest
from app.modules.users.service import UsersService

router = APIRouter(prefix="/users", tags=["users"])


def get_users_service(
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> UsersService:
    """Construct a UsersService scoped to the current request session."""
    return UsersService(db_session)


@router.get("/me", response_model=UserProfileResponse)
async def get_my_profile(
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserProfileResponse:
    """Return the authenticated user's profile."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return UserProfileResponse.model_validate(current_user)


@router.patch(
    "/me",
    response_model=UserProfileResponse,
    dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)],
)
async def update_my_profile(
    payload: UserProfileUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[UsersService, Depends(get_users_service)],
) -> UserProfileResponse:
    """Update allowlisted profile fields for the authenticated user."""
    updated = await service.update_profile(current_user, payload)
    return UserProfileResponse.model_validate(updated)
