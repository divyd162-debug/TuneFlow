from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.users.schemas import UserProfileUpdateRequest


class UsersService:
    """Domain service for authenticated user profile retrieval and updates."""

    def __init__(self, db_session: AsyncSession) -> None:
        self._db = db_session

    async def update_profile(
        self,
        user: User,
        payload: UserProfileUpdateRequest,
    ) -> User:
        """Update allowlisted profile fields for the authenticated user."""
        user.display_name = payload.display_name
        user.updated_at = datetime.now(UTC)
        await self._db.commit()
        await self._db.refresh(user)
        return user
