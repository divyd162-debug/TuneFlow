from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import (
    Argon2PasswordService,
    generate_session_token,
    hash_session_token,
)
from app.models.session import Session
from app.models.user import User
from app.modules.auth.repository import AuthRepository
from app.modules.auth.schemas import LoginRequest, RegisterRequest


@dataclass(frozen=True, slots=True)
class AuthContext:
    """Validated user and session pair resolved from a request cookie."""

    user: User
    session: Session


@dataclass(frozen=True, slots=True)
class AuthResult:
    """Result of successful registration or login including raw cookie token."""

    user: User
    session: Session
    raw_session_token: str


class AuthService:
    """Domain service managing registration, login rotation, logout, and session checks."""

    def __init__(
        self,
        *,
        repo: AuthRepository,
        db_session: AsyncSession,
        password_service: Argon2PasswordService,
        settings: Settings,
    ) -> None:
        self._repo = repo
        self._db = db_session
        self._passwords = password_service
        self._settings = settings

    async def register(
        self,
        payload: RegisterRequest,
        *,
        existing_session_token: str | None = None,
    ) -> AuthResult:
        """Register a listener account and establish a new server-side session."""
        existing = await self._repo.get_user_by_email(payload.email)
        # Release the read connection before CPU/memory-intensive Argon2id hashing.
        await self._db.rollback()
        if existing is not None:
            raise AppError(
                status.HTTP_409_CONFLICT,
                "email_already_exists",
                "An account with this email already exists",
            )

        password_hash = await self._passwords.hash_password(payload.password)
        now = datetime.now(UTC)

        if existing_session_token and len(existing_session_token) <= 128:
            await self._repo.revoke_session_by_token_hash(
                hash_session_token(existing_session_token),
                now,
            )

        # Self-registration always enforces role='listener' regardless of client payload.
        user = await self._repo.create_user(
            email=payload.email,
            password_hash=password_hash,
            display_name=payload.display_name,
            role="listener",
        )

        raw_token = generate_session_token()
        expires_at = now + timedelta(hours=self._settings.session_ttl_hours)
        session = await self._repo.create_session(
            user_id=user.id,
            token_hash=hash_session_token(raw_token),
            created_at=now,
            expires_at=expires_at,
        )
        await self._db.commit()
        return AuthResult(user=user, session=session, raw_session_token=raw_token)

    async def login(
        self,
        payload: LoginRequest,
        *,
        existing_session_token: str | None = None,
    ) -> AuthResult:
        """Authenticate credentials, rotate only the current browser session, and issue cookie."""
        user = await self._repo.get_user_by_email(payload.email)
        if user is None:
            # Release DB connection before dummy Argon2id verification.
            await self._db.rollback()
            await self._passwords.verify_dummy_password(payload.password)
            raise AppError(
                status.HTTP_401_UNAUTHORIZED,
                "invalid_credentials",
                "Invalid email or password",
            )

        user_id = user.id
        stored_hash = user.password_hash
        is_active = user.is_active
        # Never hold a DB pool connection open while waiting on or running Argon2id.
        await self._db.rollback()

        is_valid = await self._passwords.verify_password(stored_hash, payload.password)
        if not is_valid or not is_active:
            raise AppError(
                status.HTTP_401_UNAUTHORIZED,
                "invalid_credentials",
                "Invalid email or password",
            )

        upgraded_hash: str | None = None
        if self._passwords.check_needs_rehash(stored_hash):
            upgraded_hash = await self._passwords.hash_password(payload.password)

        fresh_user = await self._repo.get_user_by_id(user_id)
        if fresh_user is None or not fresh_user.is_active:
            await self._db.rollback()
            raise AppError(
                status.HTTP_401_UNAUTHORIZED,
                "invalid_credentials",
                "Invalid email or password",
            )

        now = datetime.now(UTC)
        if upgraded_hash is not None:
            await self._repo.update_user_password_hash(fresh_user.id, upgraded_hash, now)
            fresh_user.password_hash = upgraded_hash

        # Rotate only the current browser session; leave sessions on other devices intact.
        if existing_session_token and len(existing_session_token) <= 128:
            await self._repo.revoke_session_by_token_hash(
                hash_session_token(existing_session_token),
                now,
            )

        raw_token = generate_session_token()
        expires_at = now + timedelta(hours=self._settings.session_ttl_hours)
        session = await self._repo.create_session(
            user_id=fresh_user.id,
            token_hash=hash_session_token(raw_token),
            created_at=now,
            expires_at=expires_at,
        )
        await self._db.commit()
        return AuthResult(user=fresh_user, session=session, raw_session_token=raw_token)

    async def logout(self, raw_session_token: str | None) -> None:
        """Revoke the current server-side session idempotently if a token was presented."""
        if not raw_session_token or len(raw_session_token) > 128:
            return
        now = datetime.now(UTC)
        updated = await self._repo.revoke_session_by_token_hash(
            hash_session_token(raw_session_token),
            now,
        )
        if updated > 0:
            await self._db.commit()

    async def resolve_session(self, raw_session_token: str | None) -> AuthContext | None:
        """Validate a raw session cookie token and enforce expiry, revocation, and user status."""
        if not raw_session_token or len(raw_session_token) > 128:
            return None

        session = await self._repo.get_session_with_user_by_token_hash(
            hash_session_token(raw_session_token)
        )
        if session is None or session.revoked_at is not None:
            return None

        now = datetime.now(UTC)
        if session.expires_at <= now:
            return None

        user = session.user
        if user is None or not user.is_active:
            return None

        throttle = timedelta(seconds=self._settings.session_last_seen_update_interval_seconds)
        if (now - session.last_seen_at) >= throttle:
            await self._repo.touch_session_last_seen(session.id, now)
            await self._db.commit()
            session.last_seen_at = now

        return AuthContext(user=user, session=session)
