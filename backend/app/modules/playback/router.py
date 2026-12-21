import json
import logging
import time
import uuid
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.errors import AppError
from app.core.rate_limit import (
    SlidingWindowRateLimiter,
    build_rate_limit_busy_response,
    build_rate_limit_response,
    compute_limiter_bucket_budgets,
    normalize_rate_limit_ip,
    resolve_client_ip,
)
from app.core.security import validate_origin_and_referer
from app.models.user import User
from app.modules.auth.dependencies import (
    get_current_user,
    require_csrf,
    require_origin_and_referer,
)
from app.modules.catalog.repository import CatalogRepository
from app.modules.catalog.schemas import PaginatedResponse
from app.modules.media.interface import MediaStorage
from app.modules.media.local import LocalStorage
from app.modules.playback.repository import PlaybackRepository
from app.modules.playback.schemas import (
    PlaybackUrlResponse,
    PlayEventCreateRequest,
    PlayEventRecordResponse,
    RecentlyPlayedItem,
)
from app.modules.playback.service import PlaybackService

logger = logging.getLogger(__name__)
router = APIRouter(tags=["playback"])

_PLAYBACK_BUSY_CODE = "playback_service_busy"
_PLAYBACK_BUSY_MESSAGE = "Playback service is temporarily busy. Please try again later."
_NO_STORE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Pragma": "no-cache",
}


def _raise_app_error_from_response(
    error_response: JSONResponse,
    *,
    cause: Exception | None = None,
) -> NoReturn:
    """Convert a core error JSONResponse into an AppError for dependency short-circuiting."""
    payload = json.loads(bytes(error_response.body))
    error = payload["error"]
    headers = (
        {"Retry-After": error_response.headers["Retry-After"]}
        if "Retry-After" in error_response.headers
        else None
    )
    app_error = AppError(
        error_response.status_code,
        str(error["code"]),
        str(error["message"]),
        headers=headers,
    )
    if cause is not None:
        raise app_error from cause
    raise app_error


async def _validate_json_request_body(request: Request) -> None:
    """Require `application/json` Content-Type and empty body or `{}`."""
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise AppError(415, "unsupported_media_type", "Content-Type must be application/json")

    raw_body = await request.body()
    if not raw_body.strip():
        return

    try:
        parsed = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppError(400, "invalid_json", "Request body must be valid JSON") from exc

    if not isinstance(parsed, dict) or len(parsed) > 0:
        raise AppError(422, "validation_error", "Request body must be empty or {}")


def get_playback_rate_limiter(request: Request) -> SlidingWindowRateLimiter:
    """Return the per-app-instance sliding-window rate limiter for playback URLs."""
    limiter: SlidingWindowRateLimiter | None = getattr(
        request.app.state, "playback_rate_limiter", None
    )
    if limiter is None:
        settings = get_settings()
        budgets = compute_limiter_bucket_budgets(settings.rate_limit_max_total_buckets)
        limiter = SlidingWindowRateLimiter(
            max_requests=settings.playback_rate_limit_per_minute,
            window_seconds=60,
            max_buckets=budgets["playback_ip"],
        )
        request.app.state.playback_rate_limiter = limiter
    return limiter


def get_playback_storage(request: Request) -> MediaStorage:
    """Construct the configured MediaStorage backend with absolute stream base URL."""
    settings = get_settings()
    base_url = str(request.base_url).rstrip("/")
    return LocalStorage(
        local_media_root=settings.local_media_root,
        signing_secret=settings.media_signing_secret,
        stream_base_url=f"{base_url}{settings.api_v1_prefix}/media/stream",
    )


def get_playback_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    storage: Annotated[MediaStorage, Depends(get_playback_storage)],
) -> PlaybackService:
    """Build a PlaybackService scoped to the request DB session and MediaStorage."""
    settings = get_settings()
    return PlaybackService(
        catalog_repo=CatalogRepository(session),
        storage=storage,
        url_ttl_seconds=settings.media_url_ttl_seconds,
    )


@router.post("/tracks/{track_id}/playback-url", response_model=PlaybackUrlResponse)
async def create_playback_url(
    track_id: uuid.UUID,
    request: Request,
    service: Annotated[PlaybackService, Depends(get_playback_service)],
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_playback_rate_limiter)],
) -> PlaybackUrlResponse | Response:
    """Issue a short-lived signed playback URL for a published track."""
    settings = get_settings()
    validate_origin_and_referer(request, settings.frontend_origin)
    await _validate_json_request_body(request)

    client_ip = normalize_rate_limit_ip(resolve_client_ip(request, settings.trusted_proxy_ips))
    decision = await limiter.check(client_ip)
    if not decision.allowed:
        if decision.capacity_exhausted:
            return build_rate_limit_busy_response(decision.retry_after_seconds)
        return build_rate_limit_response(decision.retry_after_seconds)

    return await service.create_playback_url(track_id)


def get_playback_events_rate_limiter(request: Request) -> SlidingWindowRateLimiter:
    """Return the per-app-instance per-user sliding-window limiter for play events."""
    limiter: SlidingWindowRateLimiter | None = getattr(
        request.app.state, "playback_events_rate_limiter", None
    )
    if limiter is None:
        settings = get_settings()
        clock = getattr(request.app.state, "rate_limit_clock", time.monotonic)
        budgets = compute_limiter_bucket_budgets(settings.rate_limit_max_total_buckets)
        limiter = SlidingWindowRateLimiter(
            max_requests=settings.playback_events_rate_limit,
            window_seconds=settings.playback_events_window_seconds,
            clock=clock,
            max_buckets=budgets["playback_events"],
        )
        request.app.state.playback_events_rate_limiter = limiter
    return limiter


async def require_playback_events_user_rate_limit(
    current_user: Annotated[User, Depends(get_current_user)],
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_playback_events_rate_limiter)],
) -> None:
    """Enforce strictly per-user sliding-window limits for authenticated play events."""
    bucket_key = f"playback_events:user:{current_user.id}"
    try:
        decision = await limiter.check(bucket_key)
    except Exception as exc:
        logger.warning(
            "Rate limiter failure on scope=playback_events: %s",
            type(exc).__name__,
        )
        _raise_app_error_from_response(
            build_rate_limit_busy_response(
                5,
                code=_PLAYBACK_BUSY_CODE,
                message=_PLAYBACK_BUSY_MESSAGE,
            ),
            cause=exc,
        )

    if decision.allowed:
        return

    retry_after = max(1, decision.retry_after_seconds)
    if decision.capacity_exhausted:
        logger.warning(
            "Rate limit capacity exhausted on scope=playback_events retry_after=%s",
            retry_after,
        )
        _raise_app_error_from_response(
            build_rate_limit_busy_response(
                decision.retry_after_seconds,
                code=_PLAYBACK_BUSY_CODE,
                message=_PLAYBACK_BUSY_MESSAGE,
            )
        )

    logger.warning(
        "Rate limit exceeded on scope=playback_events retry_after=%s",
        retry_after,
    )
    _raise_app_error_from_response(build_rate_limit_response(decision.retry_after_seconds))


def get_playback_events_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    storage: Annotated[MediaStorage, Depends(get_playback_storage)],
) -> PlaybackService:
    """Build a PlaybackService wired for play-event recording on the request DB session."""
    settings = get_settings()
    return PlaybackService(
        catalog_repo=CatalogRepository(session),
        storage=storage,
        url_ttl_seconds=settings.media_url_ttl_seconds,
        db_session=session,
        playback_repo=PlaybackRepository(session),
    )


@router.post(
    "/playback/events",
    response_model=PlayEventRecordResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_200_OK: {
            "model": PlayEventRecordResponse,
            "description": "Event deduplicated or below meaningful-play threshold",
        }
    },
    dependencies=[
        Depends(require_origin_and_referer),
        Depends(require_csrf),
        Depends(require_playback_events_user_rate_limit),
    ],
)
async def record_play_event(
    payload: PlayEventCreateRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaybackService, Depends(get_playback_events_service)],
) -> PlayEventRecordResponse:
    """Record or deduplicate a single best-effort listening event for the current user."""
    result = await service.record_play_event(
        user_id=current_user.id,
        request=payload,
    )
    response.status_code = (
        status.HTTP_201_CREATED if result.reason == "recorded" else status.HTTP_200_OK
    )
    return result


@router.get("/me/recently-played", response_model=PaginatedResponse[RecentlyPlayedItem])
async def list_recently_played(
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PlaybackService, Depends(get_playback_events_service)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> PaginatedResponse[RecentlyPlayedItem]:
    """Return the authenticated user's collapsed recently-played listening history."""
    result = await service.list_recently_played(
        user_id=current_user.id,
        page=page,
        page_size=page_size,
    )
    response.headers.update(_NO_STORE_HEADERS)
    return result
