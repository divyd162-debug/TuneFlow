import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import AppError
from app.models.session import Session
from app.models.user import User


class AuthRepository:
    """Async PostgreSQL persistence for user accounts and opaque server-side sessions."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_user_by_email(self, normalized_email: str) -> User | None:
        """Return a user matching an already-normalized lowercase email address."""
        stmt = select(User).where(User.email == normalized_email)
        return await self._session.scalar(stmt)

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        """Return a user by primary key."""
        stmt = select(User).where(User.id == user_id)
        return await self._session.scalar(stmt)

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str,
        role: str = "listener",
    ) -> User:
        """Insert a new user account, mapping unique email conflicts to HTTP 409."""
        user = User(
            email=email,
            password_hash=password_hash,
            display_name=display_name,
            role=role,
            is_active=True,
        )
        self._session.add(user)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            sqlstate = getattr(exc.orig, "sqlstate", None)
            if sqlstate == "23505" or "uq_users_email" in str(exc.orig):
                raise AppError(
                    409,
                    "email_already_exists",
                    "An account with this email already exists",
                ) from exc
            raise
        return user

    async def update_user_password_hash(
        self,
        user_id: uuid.UUID,
        password_hash: str,
        updated_at: datetime,
    ) -> None:
        """Persist an upgraded Argon2id password hash."""
        stmt = (
            update(User)
            .where(User.id == user_id)
            .values(password_hash=password_hash, updated_at=updated_at)
        )
        await self._session.execute(stmt)

    async def create_session(
        self,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> Session:
        """Persist a new hashed opaque session row."""
        db_session = Session(
            user_id=user_id,
            token_hash=token_hash,
            created_at=created_at,
            expires_at=expires_at,
            last_seen_at=created_at,
            revoked_at=None,
        )
        self._session.add(db_session)
        await self._session.flush()
        return db_session

    async def get_session_with_user_by_token_hash(self, token_hash: str) -> Session | None:
        """Load a session and its owning user by SHA-256 token hash."""
        stmt = (
            select(Session)
            .options(selectinload(Session.user))
            .where(Session.token_hash == token_hash)
        )
        return await self._session.scalar(stmt)

    async def revoke_session_by_token_hash(self, token_hash: str, revoked_at: datetime) -> int:
        """Revoke a single unrevoked session matching token_hash; return rows updated."""
        stmt = (
            update(Session)
            .where(Session.token_hash == token_hash, Session.revoked_at.is_(None))
            .values(revoked_at=revoked_at)
            .returning(Session.id)
        )
        result = await self._session.execute(stmt)
        return len(result.scalars().all())

    async def touch_session_last_seen(self, session_id: uuid.UUID, seen_at: datetime) -> None:
        """Update last_seen_at for an active session."""
        stmt = update(Session).where(Session.id == session_id).values(last_seen_at=seen_at)
        await self._session.execute(stmt)
