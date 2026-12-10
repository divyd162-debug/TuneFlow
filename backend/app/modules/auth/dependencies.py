from typing import Annotated

from fastapi import Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.errors import AppError
from app.core.security import Argon2PasswordService
from app.models.user import User
from app.modules.auth.repository import AuthRepository
from app.modules.auth.service import AuthContext, AuthService


def get_password_service(request: Request) -> Argon2PasswordService:
    """Return the per-app-instance bounded Argon2PasswordService."""
    service: Argon2PasswordService | None = getattr(request.app.state, "password_service", None)
    if service is None:
        settings = get_settings()
        service = Argon2PasswordService(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_cost,
            parallelism=settings.argon2_parallelism,
            max_concurrency=settings.argon2_max_concurrency,
            acquire_timeout_seconds=settings.argon2_acquire_timeout_seconds,
            execution_timeout_seconds=settings.argon2_execution_timeout_seconds,
        )
        request.app.state.password_service = service
    return service


def get_auth_service(
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    password_service: Annotated[Argon2PasswordService, Depends(get_password_service)],
) -> AuthService:
    """Construct an AuthService scoped to the current request session."""
    return AuthService(
        repo=AuthRepository(db_session),
        db_session=db_session,
        password_service=password_service,
        settings=get_settings(),
    )


async def get_optional_auth_context(
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthContext | None:
    """Resolve the current authenticated user/session if a valid cookie is present."""
    settings = get_settings()
    raw_token = request.cookies.get(settings.session_cookie_name)
    return await auth_service.resolve_session(raw_token)


async def get_current_auth_context(
    auth_ctx: Annotated[AuthContext | None, Depends(get_optional_auth_context)],
) -> AuthContext:
    """Require an authenticated active user and valid session; raise 401 otherwise."""
    if auth_ctx is None:
        raise AppError(
            status.HTTP_401_UNAUTHORIZED,
            "unauthenticated",
            "Authentication required",
        )
    return auth_ctx


async def get_current_user(
    auth_ctx: Annotated[AuthContext, Depends(get_current_auth_context)],
) -> User:
    """Return the authenticated User ORM entity."""
    return auth_ctx.user
