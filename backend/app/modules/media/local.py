import asyncio
import errno
import hashlib
import hmac
import mimetypes
import os
import re
import stat
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from app.core.errors import AppError
from app.modules.media.interface import MediaObjectInfo

_VALID_KEY_RE = re.compile(r"^[a-zA-Z0-9/_\-.]+$")

_AUDIO_CONTENT_TYPES: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
}


def validate_media_key(object_key: str) -> list[str]:
    """Validate an opaque media key and return its path segments."""
    if not object_key or object_key != object_key.strip():
        raise AppError(400, "invalid_media_key", "Invalid media key")
    if (
        object_key.startswith("/")
        or object_key.endswith("/")
        or "\\" in object_key
        or "\x00" in object_key
    ):
        raise AppError(400, "invalid_media_key", "Invalid media key")
    if not _VALID_KEY_RE.fullmatch(object_key):
        raise AppError(400, "invalid_media_key", "Invalid media key")

    segments = object_key.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        raise AppError(400, "invalid_media_key", "Invalid media key")
    return segments


def sign_media_url(secret: str, allowed_method: str, object_key: str, exp: int) -> str:
    """Compute an HMAC-SHA256 signature for a media capability URL."""
    payload = f"{allowed_method}:{object_key}:{exp}".encode()
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_media_signature(
    secret: str,
    allowed_method: str,
    object_key: str,
    exp: int,
    sig: str,
) -> bool:
    """Verify an HMAC-SHA256 media signature in constant time."""
    expected = sign_media_url(secret, allowed_method, object_key, exp)
    return hmac.compare_digest(expected, sig)


def _infer_content_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in _AUDIO_CONTENT_TYPES:
        return _AUDIO_CONTENT_TYPES[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def _supports_dir_fd_nofollow() -> bool:
    return (
        hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY") and os.open in os.supports_dir_fd
    )


class LocalStorage:
    """Local filesystem MediaStorage with symlink/traversal protection and async chunking."""

    def __init__(
        self,
        local_media_root: str | Path,
        signing_secret: str,
        stream_base_url: str = "/api/v1/media/stream",
    ) -> None:
        self.root_path = Path(local_media_root).resolve()
        self._signing_secret = signing_secret
        self._stream_base_url = stream_base_url.rstrip("?")

    def create_read_url(self, object_key: str, expires_in_seconds: int) -> tuple[str, datetime]:
        """Create an HMAC-signed GET-capability URL for streaming the object."""
        validate_media_key(object_key)
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_in_seconds)
        exp = int(expires_at.timestamp())
        sig = sign_media_url(self._signing_secret, "GET", object_key, exp)
        query = urlencode({"key": object_key, "exp": exp, "m": "GET", "sig": sig})
        return f"{self._stream_base_url}?{query}", expires_at

    async def head_object(self, object_key: str) -> MediaObjectInfo | None:
        """Return size and content type for an existing regular file, or None if missing."""
        segments = validate_media_key(object_key)
        return await asyncio.to_thread(self._head_object_sync, object_key, segments)

    def _head_object_sync(self, object_key: str, segments: list[str]) -> MediaObjectInfo | None:
        try:
            fd, st = self._open_safe_file_sync(object_key, segments)
        except AppError as exc:
            if exc.status_code == 404:
                return None
            raise
        try:
            return MediaObjectInfo(
                size_bytes=st.st_size,
                content_type=_infer_content_type(segments[-1]),
            )
        finally:
            os.close(fd)

    async def open_range_stream(
        self,
        object_key: str,
        start: int,
        end: int,
        chunk_size: int = 65536,
    ) -> AsyncIterator[bytes]:
        """Stream bytes [start, end] in fixed chunks using non-blocking thread I/O."""
        segments = validate_media_key(object_key)
        fd, st = await asyncio.to_thread(self._open_safe_file_sync, object_key, segments)
        try:
            if st.st_size == 0 or start > end:
                return
            await asyncio.to_thread(os.lseek, fd, start, os.SEEK_SET)
            remaining = end - start + 1
            while remaining > 0:
                to_read = min(chunk_size, remaining)
                chunk = await asyncio.to_thread(os.read, fd, to_read)
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk
        finally:
            await asyncio.to_thread(os.close, fd)

    def _open_safe_file_sync(
        self, object_key: str, segments: list[str]
    ) -> tuple[int, os.stat_result]:
        if _supports_dir_fd_nofollow():
            return self._open_with_dir_fd(object_key, segments)
        return self._open_with_fallback(object_key, segments)

    def _open_with_dir_fd(self, object_key: str, segments: list[str]) -> tuple[int, os.stat_result]:
        o_nofollow = os.O_NOFOLLOW
        o_directory = os.O_DIRECTORY
        o_nonblock = getattr(os, "O_NONBLOCK", 0)
        try:
            curr_fd = os.open(self.root_path, os.O_RDONLY | o_directory | o_nofollow)
        except OSError as exc:
            raise self._map_open_error(exc) from exc

        for seg in segments[:-1]:
            try:
                next_fd = os.open(
                    seg,
                    os.O_RDONLY | o_directory | o_nofollow,
                    dir_fd=curr_fd,
                )
            except OSError as exc:
                os.close(curr_fd)
                raise self._map_open_error(exc) from exc
            os.close(curr_fd)
            curr_fd = next_fd

        try:
            file_fd = os.open(
                segments[-1],
                os.O_RDONLY | o_nofollow | o_nonblock,
                dir_fd=curr_fd,
            )
        except OSError as exc:
            raise self._map_open_error(exc) from exc
        finally:
            os.close(curr_fd)

        return self._verify_opened_fd(file_fd, object_key)

    def _open_with_fallback(
        self, object_key: str, segments: list[str]
    ) -> tuple[int, os.stat_result]:
        current = self.root_path
        if not current.exists() or not current.is_dir():
            raise AppError(404, "media_not_found", "Media not found")

        for seg in segments:
            current = current / seg
            if current.is_symlink():
                raise AppError(403, "media_access_denied", "Media access denied")
            if not current.resolve().is_relative_to(self.root_path):
                raise AppError(403, "media_access_denied", "Media access denied")

        o_nonblock = getattr(os, "O_NONBLOCK", 0)
        try:
            file_fd = os.open(current, os.O_RDONLY | o_nonblock)
        except OSError as exc:
            raise self._map_open_error(exc) from exc

        return self._verify_opened_fd(file_fd, object_key)

    def _verify_opened_fd(self, file_fd: int, object_key: str) -> tuple[int, os.stat_result]:
        try:
            st = os.fstat(file_fd)
            if not stat.S_ISREG(st.st_mode):
                raise AppError(404, "media_not_found", "Media not found")
            resolved = (self.root_path / object_key).resolve()
            if not resolved.is_relative_to(self.root_path):
                raise AppError(403, "media_access_denied", "Media access denied")
            return file_fd, st
        except Exception:
            os.close(file_fd)
            raise

    @staticmethod
    def _map_open_error(exc: OSError) -> AppError:
        if exc.errno == errno.ELOOP:
            return AppError(403, "media_access_denied", "Media access denied")
        if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.EISDIR):
            return AppError(404, "media_not_found", "Media not found")
        if exc.errno == errno.EACCES:
            return AppError(403, "media_access_denied", "Media access denied")
        return AppError(404, "media_not_found", "Media not found")
