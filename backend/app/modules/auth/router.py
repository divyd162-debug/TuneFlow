from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from app.core.config import get_settings
from app.core.security import clear_session_cookie, set_session_cookie
from app.models.user import User
from app.modules.auth.dependencies import get_auth_service, get_current_user
from app.modules.auth.schemas import AuthUserResponse, LoginRequest, RegisterRequest
from app.modules.auth.service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=AuthUserResponse)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthUserResponse:
    """Create a listener account and establish an HttpOnly cookie session.

    Note: M4.2 attaches pre-auth CSRF, Origin/Referer, and rate-limit dependencies
    ahead of service execution.
    """
    settings = get_settings()
    existing_token = request.cookies.get(settings.session_cookie_name)
    result = await service.register(payload, existing_session_token=existing_token)
    set_session_cookie(
        response,
        cookie_name=settings.session_cookie_name,
        raw_token=result.raw_session_token,
        max_age_seconds=settings.session_ttl_hours * 3600,
        secure=settings.session_cookie_secure,
    )
    return AuthUserResponse.model_validate(result.user)


@router.post("/login", response_model=AuthUserResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthUserResponse:
    """Authenticate credentials and rotate the current browser session.

    Note: M4.2 attaches pre-auth CSRF, Origin/Referer, and rate-limit dependencies
    ahead of service execution.
    """
    settings = get_settings()
    existing_token = request.cookies.get(settings.session_cookie_name)
    result = await service.login(payload, existing_session_token=existing_token)
    set_session_cookie(
        response,
        cookie_name=settings.session_cookie_name,
        raw_token=result.raw_session_token,
        max_age_seconds=settings.session_ttl_hours * 3600,
        secure=settings.session_cookie_secure,
    )
    return AuthUserResponse.model_validate(result.user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> Response:
    """Revoke the current browser session idempotently and clear the session cookie."""
    settings = get_settings()
    raw_token = request.cookies.get(settings.session_cookie_name)
    await service.logout(raw_token)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(
        response,
        cookie_name=settings.session_cookie_name,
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
    return AuthUserResponse.model_validate(current_user)
