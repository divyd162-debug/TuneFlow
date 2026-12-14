from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import (
    CSRF_BOOTSTRAP_MIN_REMAINING_SECONDS,
    CSRF_PREAUTH_CTX,
    CSRF_SESSION_CTX,
    CsrfService,
    clear_csrf_cookie,
    clear_preauth_nonce_cookie,
    clear_session_cookie,
    detect_duplicate_cookies,
    set_csrf_cookie,
    set_preauth_nonce_cookie,
    set_session_cookie,
)
from app.models.user import User
from app.modules.auth.dependencies import (
    enforce_login_account_rate_limit,
    get_auth_service,
    get_csrf_service,
    get_current_user,
    get_optional_auth_context,
    get_protected_cookie_names,
    require_csrf,
    require_csrf_ip_rate_limit,
    require_login_ip_rate_limit,
    require_logout_ip_rate_limit,
    require_origin_and_referer,
    require_register_ip_rate_limit,
)
from app.modules.auth.schemas import (
    AuthUserResponse,
    CsrfTokenResponse,
    LoginRequest,
    RegisterRequest,
)
from app.modules.auth.service import AuthContext, AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_session_cookies(
    response: Response,
    *,
    raw_session_token: str,
    session_id: str,
    csrf_service: CsrfService,
) -> None:
    settings = get_settings()
    set_session_cookie(
        response,
        cookie_name=settings.session_cookie_name,
        raw_token=raw_session_token,
        max_age_seconds=settings.session_ttl_hours * 3600,
        secure=settings.session_cookie_secure,
    )
    clear_preauth_nonce_cookie(
        response,
        cookie_name=settings.preauth_nonce_cookie_name,
        secure=settings.session_cookie_secure,
    )
    rotated_csrf = csrf_service.mint_session_token(session_id)
    set_csrf_cookie(
        response,
        cookie_name=settings.csrf_cookie_name,
        token=rotated_csrf,
        max_age_seconds=settings.csrf_token_ttl_seconds,
        secure=settings.session_cookie_secure,
    )


@router.get(
    "/csrf",
    response_model=CsrfTokenResponse,
    dependencies=[Depends(require_csrf_ip_rate_limit)],
)
async def get_csrf_token(
    request: Request,
    response: Response,
    auth_ctx: Annotated[AuthContext | None, Depends(get_optional_auth_context)],
    csrf_service: Annotated[CsrfService, Depends(get_csrf_service)],
) -> CsrfTokenResponse:
    """Idempotently issue or reuse a context-bound CSRF token for browser clients."""
    settings = get_settings()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"

    if detect_duplicate_cookies(request, get_protected_cookie_names(settings)):
        raise AppError(status.HTTP_403_FORBIDDEN, "csrf_invalid", "CSRF validation failed")

    existing_csrf = request.cookies.get(settings.csrf_cookie_name)

    if auth_ctx is not None:
        if existing_csrf is not None and csrf_service.verify_token(
            existing_csrf,
            expected_ctx_type=CSRF_SESSION_CTX,
            context_id=str(auth_ctx.session.id),
            min_remaining_seconds=CSRF_BOOTSTRAP_MIN_REMAINING_SECONDS,
        ):
            return CsrfTokenResponse(csrf_token=existing_csrf)

        token = csrf_service.mint_session_token(str(auth_ctx.session.id))
        set_csrf_cookie(
            response,
            cookie_name=settings.csrf_cookie_name,
            token=token,
            max_age_seconds=settings.csrf_token_ttl_seconds,
            secure=settings.session_cookie_secure,
        )
        return CsrfTokenResponse(csrf_token=token)

    existing_nonce = request.cookies.get(settings.preauth_nonce_cookie_name)
    if (
        existing_nonce is not None
        and csrf_service.is_valid_preauth_nonce(existing_nonce)
        and existing_csrf is not None
        and csrf_service.verify_token(
            existing_csrf,
            expected_ctx_type=CSRF_PREAUTH_CTX,
            context_id=existing_nonce,
            min_remaining_seconds=CSRF_BOOTSTRAP_MIN_REMAINING_SECONDS,
        )
    ):
        return CsrfTokenResponse(csrf_token=existing_csrf)

    if csrf_service.is_valid_preauth_nonce(existing_nonce):
        assert existing_nonce is not None
        nonce = existing_nonce
    else:
        nonce = csrf_service.generate_preauth_nonce()

    set_preauth_nonce_cookie(
        response,
        cookie_name=settings.preauth_nonce_cookie_name,
        nonce=nonce,
        max_age_seconds=settings.csrf_token_ttl_seconds,
        secure=settings.session_cookie_secure,
    )
    token = csrf_service.mint_preauth_token(nonce)
    set_csrf_cookie(
        response,
        cookie_name=settings.csrf_cookie_name,
        token=token,
        max_age_seconds=settings.csrf_token_ttl_seconds,
        secure=settings.session_cookie_secure,
    )
    return CsrfTokenResponse(csrf_token=token)


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=AuthUserResponse,
    dependencies=[
        Depends(require_origin_and_referer),
        Depends(require_register_ip_rate_limit),
        Depends(require_csrf),
    ],
)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
    csrf_service: Annotated[CsrfService, Depends(get_csrf_service)],
) -> AuthUserResponse:
    """Create a listener account, issue session cookie, and rotate CSRF context."""
    settings = get_settings()
    existing_token = request.cookies.get(settings.session_cookie_name)
    result = await service.register(payload, existing_session_token=existing_token)
    _issue_session_cookies(
        response,
        raw_session_token=result.raw_session_token,
        session_id=str(result.session.id),
        csrf_service=csrf_service,
    )
    return AuthUserResponse.model_validate(result.user)


@router.post(
    "/login",
    response_model=AuthUserResponse,
    dependencies=[
        Depends(require_origin_and_referer),
        Depends(require_login_ip_rate_limit),
        Depends(require_csrf),
    ],
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
    csrf_service: Annotated[CsrfService, Depends(get_csrf_service)],
) -> AuthUserResponse:
    """Authenticate credentials, rotate current browser session, and rotate CSRF context."""
    await enforce_login_account_rate_limit(request, normalized_email=payload.email)
    settings = get_settings()
    existing_token = request.cookies.get(settings.session_cookie_name)
    result = await service.login(payload, existing_session_token=existing_token)
    _issue_session_cookies(
        response,
        raw_session_token=result.raw_session_token,
        session_id=str(result.session.id),
        csrf_service=csrf_service,
    )
    return AuthUserResponse.model_validate(result.user)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        Depends(require_origin_and_referer),
        Depends(require_logout_ip_rate_limit),
        Depends(require_csrf),
    ],
)
async def logout(
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    """Revoke the current browser session idempotently and clear auth/CSRF cookies."""
    settings = get_settings()
    raw_token = request.cookies.get(settings.session_cookie_name)
    await service.logout(raw_token)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(
        response,
        cookie_name=settings.session_cookie_name,
        secure=settings.session_cookie_secure,
    )
    clear_csrf_cookie(
        response,
        cookie_name=settings.csrf_cookie_name,
        secure=settings.session_cookie_secure,
    )
    clear_preauth_nonce_cookie(
        response,
        cookie_name=settings.preauth_nonce_cookie_name,
        secure=settings.session_cookie_secure,
    )
    return response


@router.get("/me", response_model=AuthUserResponse)
async def get_me(
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
) -> AuthUserResponse:
    """Return the authenticated user for application bootstrap."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return AuthUserResponse.model_validate(current_user)
