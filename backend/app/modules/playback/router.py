import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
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
from app.modules.catalog.repository import CatalogRepository
from app.modules.media.interface import MediaStorage
from app.modules.media.local import LocalStorage
from app.modules.playback.schemas import PlaybackUrlResponse
from app.modules.playback.service import PlaybackService

router = APIRouter(tags=["playback"])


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
