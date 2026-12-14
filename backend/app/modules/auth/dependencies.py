import hmac
import logging
import time
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.errors import AppError
from app.core.rate_limit import (
    SlidingWindowRateLimiter,
    compute_account_rate_limit_key,
    compute_limiter_bucket_budgets,
    normalize_rate_limit_ip,
    resolve_client_ip,
)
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

logger = logging.getLogger(__name__)
_AUTH_CTX_UNRESOLVED = object()


@dataclass(frozen=True, slots=True)
class AuthRateLimiters:
    """Process-local auth sliding-window limiters sharing the worker bucket budget."""

    login_ip: SlidingWindowRateLimiter
    login_acct: SlidingWindowRateLimiter
    register_ip: SlidingWindowRateLimiter
    logout_ip: SlidingWindowRateLimiter
    csrf_ip: SlidingWindowRateLimiter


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


def get_auth_rate_limiters(request: Request) -> AuthRateLimiters:
    """Return the per-app-instance auth rate limiters with bounded aggregate buckets."""
    limiters: AuthRateLimiters | None = getattr(request.app.state, "auth_rate_limiters", None)
    if limiters is None:
        settings = get_settings()
        clock = getattr(request.app.state, "rate_limit_clock", time.monotonic)
        budgets = compute_limiter_bucket_budgets(settings.rate_limit_max_total_buckets)
        limiters = AuthRateLimiters(
            login_ip=SlidingWindowRateLimiter(
                max_requests=settings.auth_login_ip_rate_limit,
                window_seconds=settings.auth_login_ip_window_seconds,
                clock=clock,
                max_buckets=budgets["login_ip"],
            ),
            login_acct=SlidingWindowRateLimiter(
                max_requests=settings.auth_login_account_rate_limit,
                window_seconds=settings.auth_login_account_window_seconds,
                clock=clock,
                max_buckets=budgets["login_acct"],
            ),
            register_ip=SlidingWindowRateLimiter(
                max_requests=settings.auth_register_ip_rate_limit,
                window_seconds=settings.auth_register_ip_window_seconds,
                clock=clock,
                max_buckets=budgets["register_ip"],
            ),
            logout_ip=SlidingWindowRateLimiter(
                max_requests=settings.auth_logout_ip_rate_limit,
                window_seconds=settings.auth_logout_ip_window_seconds,
                clock=clock,
                max_buckets=budgets["logout_ip"],
            ),
            csrf_ip=SlidingWindowRateLimiter(
                max_requests=settings.auth_csrf_ip_rate_limit,
                window_seconds=settings.auth_csrf_ip_window_seconds,
                clock=clock,
                max_buckets=budgets["csrf_ip"],
            ),
        )
        request.app.state.auth_rate_limiters = limiters
    return limiters


async def _enforce_rate_limit(
    limiter: SlidingWindowRateLimiter,
    *,
    bucket_key: str,
    scope: str,
) -> None:
    try:
        decision = await limiter.check(bucket_key)
    except Exception as exc:
        logger.warning("Rate limiter failure on scope=%s: %s", scope, type(exc).__name__)
        raise AppError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "auth_service_busy",
            "Authentication service is temporarily busy. Please try again later.",
            headers={"Retry-After": "5"},
        ) from exc

    if decision.allowed:
        return

    retry_headers = {"Retry-After": str(max(1, decision.retry_after_seconds))}
    if decision.capacity_exhausted:
        logger.warning(
            "Rate limit capacity exhausted on scope=%s retry_after=%s",
            scope,
            retry_headers["Retry-After"],
        )
        raise AppError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "auth_service_busy",
            "Authentication service is temporarily busy. Please try again later.",
            headers=retry_headers,
        )

    logger.warning(
        "Rate limit exceeded on scope=%s retry_after=%s",
        scope,
        retry_headers["Retry-After"],
    )
    raise AppError(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "rate_limit_exceeded",
        "Rate limit exceeded. Please try again later.",
        headers=retry_headers,
    )


def _resolved_ip_bucket(request: Request, settings: Settings) -> str:
    return normalize_rate_limit_ip(resolve_client_ip(request, settings.trusted_proxy_ips))


async def require_login_ip_rate_limit(
    request: Request,
    limiters: Annotated[AuthRateLimiters, Depends(get_auth_rate_limiters)],
) -> None:
    """Enforce per-IP sliding-window limit on POST /auth/login before session/CSRF checks."""
    settings = get_settings()
    ip_bucket = _resolved_ip_bucket(request, settings)
    await _enforce_rate_limit(
        limiters.login_ip,
        bucket_key=f"login:ip:{ip_bucket}",
        scope="login_ip",
    )


async def enforce_login_account_rate_limit(
    request: Request,
    *,
    normalized_email: str,
) -> None:
    """Enforce per-IP + HMAC-email limit after normalization and before AuthService/Argon2."""
    settings = get_settings()
    limiters = get_auth_rate_limiters(request)
    ip_bucket = _resolved_ip_bucket(request, settings)
    key = compute_account_rate_limit_key(
        client_ip=ip_bucket,
        normalized_email=normalized_email,
        secret=settings.rate_limit_key_secret,
    )
    await _enforce_rate_limit(
        limiters.login_acct,
        bucket_key=key,
        scope="login_account",
    )


async def require_register_ip_rate_limit(
    request: Request,
    limiters: Annotated[AuthRateLimiters, Depends(get_auth_rate_limiters)],
) -> None:
    """Enforce per-IP sliding-window limit on POST /auth/register before session/CSRF checks."""
    settings = get_settings()
    ip_bucket = _resolved_ip_bucket(request, settings)
    await _enforce_rate_limit(
        limiters.register_ip,
        bucket_key=f"register:ip:{ip_bucket}",
        scope="register_ip",
    )


async def require_logout_ip_rate_limit(
    request: Request,
    limiters: Annotated[AuthRateLimiters, Depends(get_auth_rate_limiters)],
) -> None:
    """Enforce per-IP sliding-window limit on POST /auth/logout before session/CSRF checks."""
    settings = get_settings()
    ip_bucket = _resolved_ip_bucket(request, settings)
    await _enforce_rate_limit(
        limiters.logout_ip,
        bucket_key=f"logout:ip:{ip_bucket}",
        scope="logout_ip",
    )


async def require_csrf_ip_rate_limit(
    request: Request,
    limiters: Annotated[AuthRateLimiters, Depends(get_auth_rate_limiters)],
) -> None:
    """Enforce per-IP sliding-window limit on GET /auth/csrf before session lookup/minting."""
    settings = get_settings()
    ip_bucket = _resolved_ip_bucket(request, settings)
    await _enforce_rate_limit(
        limiters.csrf_ip,
        bucket_key=f"csrf:ip:{ip_bucket}",
        scope="csrf_ip",
    )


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


async def require_admin(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Require an active authenticated administrator account."""
    if current_user.role != "admin":
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "forbidden",
            "Administrator privileges required",
        )
    return current_user
