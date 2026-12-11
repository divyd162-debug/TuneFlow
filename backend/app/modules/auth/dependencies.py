import hmac
from typing import Annotated

from fastapi import Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.errors import AppError
from app.core.security import (
    CSRF_PREAUTH_CTX,
    CSRF_SESSION_CTX,
    Argon2PasswordService,
    CsrfService,
    detect_duplicate_cookies,
    validate_origin_and_referer,
)
from app.models.user import User
from app.modules.auth.repository import AuthRepository
from app.modules.auth.service import AuthContext, AuthService

_AUTH_CTX_UNRESOLVED = object()


def get_protected_cookie_names(settings: Settings) -> set[str]:
    """Return cookie names whose duplication in raw Cookie headers must fail closed."""
    return {
        settings.session_cookie_name,
        settings.csrf_cookie_name,
        settings.preauth_nonce_cookie_name,
    }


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


def get_csrf_service(request: Request) -> CsrfService:
    """Return the per-app-instance signed CSRF token service."""
    service: CsrfService | None = getattr(request.app.state, "csrf_service", None)
    if service is None:
        settings = get_settings()
        service = CsrfService(
            secret=settings.csrf_secret,
            ttl_seconds=settings.csrf_token_ttl_seconds,
        )
        request.app.state.csrf_service = service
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
    """Resolve the current authenticated user/session once per request if a valid cookie exists."""
    cached = getattr(request.state, "resolved_auth_context", _AUTH_CTX_UNRESOLVED)
    if cached is None or isinstance(cached, AuthContext):
        return cached

    settings = get_settings()
    if detect_duplicate_cookies(request, {settings.session_cookie_name}):
        request.state.resolved_auth_context = None
        return None

    raw_token = request.cookies.get(settings.session_cookie_name)
    auth_ctx = await auth_service.resolve_session(raw_token)
    request.state.resolved_auth_context = auth_ctx
    return auth_ctx


async def require_origin_and_referer(request: Request) -> None:
    """Enforce configured Origin/Referer validation before CSRF and downstream logic."""
    settings = get_settings()
    validate_origin_and_referer(request, settings.frontend_origin)


async def require_csrf(
    request: Request,
    csrf_service: Annotated[CsrfService, Depends(get_csrf_service)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> None:
    """Validate Double-Submit cookie/header equality, HMAC signature, and context binding."""
    settings = get_settings()
    if detect_duplicate_cookies(request, get_protected_cookie_names(settings)):
        raise AppError(status.HTTP_403_FORBIDDEN, "csrf_invalid", "CSRF validation failed")

    header_token = request.headers.get("x-csrf-token")
    cookie_token = request.cookies.get(settings.csrf_cookie_name)
    if (
        not header_token
        or not cookie_token
        or len(header_token) > 512
        or len(cookie_token) > 512
        or not hmac.compare_digest(header_token, cookie_token)
    ):
        raise AppError(status.HTTP_403_FORBIDDEN, "csrf_invalid", "CSRF validation failed")

    # Pre-check format + signature + expiration before touching PostgreSQL for session binding.
    if not csrf_service.verify_signature_and_expiry(cookie_token):
        raise AppError(status.HTTP_403_FORBIDDEN, "csrf_invalid", "CSRF validation failed")

    auth_ctx = await get_optional_auth_context(request, auth_service)
    if auth_ctx is not None:
        is_valid = csrf_service.verify_token(
            cookie_token,
            expected_ctx_type=CSRF_SESSION_CTX,
            context_id=str(auth_ctx.session.id),
        )
    else:
        preauth_nonce = request.cookies.get(settings.preauth_nonce_cookie_name)
        if not csrf_service.is_valid_preauth_nonce(preauth_nonce):
            raise AppError(status.HTTP_403_FORBIDDEN, "csrf_invalid", "CSRF validation failed")
        assert preauth_nonce is not None
        is_valid = csrf_service.verify_token(
            cookie_token,
            expected_ctx_type=CSRF_PREAUTH_CTX,
            context_id=preauth_nonce,
        )

    if not is_valid:
        raise AppError(status.HTTP_403_FORBIDDEN, "csrf_invalid", "CSRF validation failed")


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
