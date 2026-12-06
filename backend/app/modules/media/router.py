import re
import time
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.media.interface import MediaStorage
from app.modules.media.local import LocalStorage, validate_media_key, verify_media_signature

router = APIRouter(tags=["media"])

_BYTE_RANGE_RE = re.compile(r"^(\d*)-(\d*)$")


@dataclass(frozen=True, slots=True)
class ByteRange:
    """Resolved inclusive byte range [start, end] for a 206 Partial Content response."""

    start: int
    end: int


@dataclass(frozen=True, slots=True)
class UnsatisfiableRange:
    """Marker indicating a syntactically valid but unsatisfiable byte range (416)."""

    total: int


def get_media_storage() -> MediaStorage:
    """Construct the configured MediaStorage backend."""
    settings = get_settings()
    return LocalStorage(
        local_media_root=settings.local_media_root,
        signing_secret=settings.media_signing_secret,
        stream_base_url=f"{settings.api_v1_prefix}/media/stream",
    )


def parse_range_header(
    range_header: str | None,
    total: int,
) -> ByteRange | UnsatisfiableRange | None:
    """Parse an HTTP Range header per RFC 9110 §14.1.2 (single byte-range only).

    Returns:
        - None: No Range header, or malformed/unsupported/multi-range (serve 200 OK).
        - UnsatisfiableRange: Syntactically valid range that cannot be satisfied (serve 416).
        - ByteRange: Valid inclusive [start, end] range (serve 206 Partial Content).
    """
    if range_header is None:
        return None

    stripped = range_header.strip()
    if not stripped.lower().startswith("bytes="):
        return None

    spec = stripped[6:].strip()
    if "," in spec:
        return None

    match = _BYTE_RANGE_RE.fullmatch(spec)
    if match is None:
        return None

    start_str, end_str = match.groups()
    if not start_str and not end_str:
        return None

    if total <= 0:
        return UnsatisfiableRange(total=0)

    if not start_str:
        suffix_length = int(end_str)
        if suffix_length <= 0:
            return UnsatisfiableRange(total=total)
        start = max(0, total - suffix_length)
        return ByteRange(start=start, end=total - 1)

    start = int(start_str)
    if not end_str:
        if start >= total:
            return UnsatisfiableRange(total=total)
        return ByteRange(start=start, end=total - 1)

    end = int(end_str)
    if start > end or start >= total:
        return UnsatisfiableRange(total=total)

    return ByteRange(start=start, end=min(end, total - 1))


@router.api_route("/media/stream", methods=["GET", "HEAD"])
async def stream_media(
    request: Request,
    storage: Annotated[MediaStorage, Depends(get_media_storage)],
    key: str | None = Query(default=None),
    exp: str | None = Query(default=None),
    m: str | None = Query(default=None),
    sig: str | None = Query(default=None),
) -> Response:
    """Stream local audio with HMAC-signed GET-capability URLs and HTTP Range support."""
    if key is None or exp is None or m != "GET" or sig is None:
        raise AppError(403, "media_url_expired", "Media URL is invalid or expired")

    if request.method not in {"GET", "HEAD"}:
        raise AppError(403, "media_url_expired", "Media URL is invalid or expired")

    try:
        exp_int = int(exp)
    except ValueError as exc:
        raise AppError(403, "media_url_expired", "Media URL is invalid or expired") from exc

    if exp_int < int(time.time()):
        raise AppError(403, "media_url_expired", "Media URL is invalid or expired")

    settings = get_settings()
    if not verify_media_signature(settings.media_signing_secret, "GET", key, exp_int, sig):
        raise AppError(403, "media_url_expired", "Media URL is invalid or expired")

    validate_media_key(key)

    info = await storage.head_object(key)
    if info is None:
        raise AppError(404, "media_not_found", "Media not found")

    total = info.size_bytes
    parsed_range = parse_range_header(request.headers.get("range"), total)

    base_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
    }

    if isinstance(parsed_range, UnsatisfiableRange):
        return Response(
            status_code=416,
            headers={
                **base_headers,
                "Content-Range": f"bytes */{parsed_range.total}",
            },
        )

    if isinstance(parsed_range, ByteRange):
        content_length = parsed_range.end - parsed_range.start + 1
        headers = {
            **base_headers,
            "Content-Type": info.content_type,
            "Content-Length": str(content_length),
            "Content-Range": f"bytes {parsed_range.start}-{parsed_range.end}/{total}",
        }
        if request.method == "HEAD":
            return Response(status_code=206, headers=headers)
        return StreamingResponse(
            storage.open_range_stream(key, parsed_range.start, parsed_range.end),
            status_code=206,
            headers=headers,
            media_type=info.content_type,
        )

    headers = {
        **base_headers,
        "Content-Type": info.content_type,
        "Content-Length": str(total),
    }
    if request.method == "HEAD" or total == 0:
        return Response(status_code=200, headers=headers)

    return StreamingResponse(
        storage.open_range_stream(key, 0, total - 1),
        status_code=200,
        headers=headers,
        media_type=info.content_type,
    )
