import asyncio
import contextlib
import contextvars
import hashlib
import logging
import math
import re
import secrets
import threading
from collections.abc import Callable
from typing import TypeVar

import argon2
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Response, status

from app.core.errors import AppError

logger = logging.getLogger(__name__)

T = TypeVar("T")

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128

# Canonical accepted-email policy shared across Pydantic schemas, 0003 preflight, and PostgreSQL.
CANONICAL_EMAIL_PG_REGEX = (
    r"^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"([a-z]{2,63}|xn--[a-z0-9]{1,59})$"
)
CANONICAL_EMAIL_PG_SQL_LITERAL = CANONICAL_EMAIL_PG_REGEX.replace("'", "''")
RESERVED_EMAIL_TLD_PG_REGEX = r"\.(arpa|invalid|local|localhost|onion|test)$"

CANONICAL_EMAIL_RE = re.compile(CANONICAL_EMAIL_PG_REGEX)
RESERVED_EMAIL_TLD_RE = re.compile(RESERVED_EMAIL_TLD_PG_REGEX)


def normalize_email(raw_email: str) -> str:
    """Normalize an email address by trimming outer whitespace and lowercasing."""
    return raw_email.strip().lower()


def validate_canonical_email(normalized: str) -> str:
    """Validate an already-normalized email against TuneFlow's canonical email policy."""
    if not normalized.isascii():
        local, sep, dom = normalized.partition("@")
        if not sep or not local.isascii():
            raise ValueError("Email address must contain ASCII characters only")
        try:
            dom = dom.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("Invalid email domain") from exc
        normalized = f"{local}@{dom}"

    normalized = normalized.lower()
    if not (3 <= len(normalized) <= 254):
        raise ValueError("Email address must be between 3 and 254 characters")

    local_part, sep, domain_part = normalized.partition("@")
    if not sep or not (1 <= len(local_part) <= 64) or not (1 <= len(domain_part) <= 253):
        raise ValueError("Email address segment length is out of range")

    if not CANONICAL_EMAIL_RE.match(normalized) or RESERVED_EMAIL_TLD_RE.search(normalized):
        raise ValueError("Invalid email address format")

    return normalized


def generate_session_token() -> str:
    """Generate an opaque cryptographically random token with 256 bits of entropy."""
    return secrets.token_urlsafe(32)


def hash_session_token(raw_token: str) -> str:
    """Return the 64-character SHA-256 hex digest of a session token."""
    return hashlib.sha256(raw_token.encode("ascii")).hexdigest()


def set_session_cookie(
    response: Response,
    *,
    cookie_name: str,
    raw_token: str,
    max_age_seconds: int,
    secure: bool,
) -> None:
    """Set the HttpOnly host-only session cookie with TuneFlow security attributes."""
    response.set_cookie(
        key=cookie_name,
        value=raw_token,
        max_age=max_age_seconds,
        path="/",
        domain=None,
        secure=secure,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(
    response: Response,
    *,
    cookie_name: str,
    secure: bool,
) -> None:
    """Clear the session cookie using matching Path/SameSite/Secure/HttpOnly attributes."""
    response.delete_cookie(
        key=cookie_name,
        path="/",
        domain=None,
        secure=secure,
        httponly=True,
        samesite="lax",
    )


class Argon2PasswordService:
    """Off-event-loop, concurrency-bounded Argon2id password hashing and verification.

    Security & resource invariants:
    - Submitted passwords are NEVER trimmed, lowercased, or Unicode-normalized.
    - All Argon2id operations run via `loop.run_in_executor(...)` off the asyncio event loop.
    - A per-process `asyncio.Semaphore` bounds simultaneous Argon2id memory allocations.
    - Permits are released ONLY when the underlying executor future finishes (protected by
      `asyncio.shield`), so client cancellations or execution timeouts never leak slots or
      allow extra concurrent Argon2id threads to pile up in RAM.
    """

    def __init__(
        self,
        *,
        time_cost: int = 3,
        memory_cost: int = 65536,
        parallelism: int = 4,
        max_concurrency: int = 4,
        acquire_timeout_seconds: float = 2.0,
        execution_timeout_seconds: float = 5.0,
        hasher: argon2.PasswordHasher | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        if acquire_timeout_seconds <= 0 or execution_timeout_seconds <= 0:
            raise ValueError("timeouts must be positive")

        self._hasher = hasher or argon2.PasswordHasher(
            time_cost=time_cost,
            memory_cost=memory_cost,
            parallelism=parallelism,
            hash_len=32,
            salt_len=16,
            type=argon2.Type.ID,
        )
        self._max_concurrency = max_concurrency
        self._acquire_timeout = acquire_timeout_seconds
        self._execution_timeout = execution_timeout_seconds
        self._semaphore_loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None
        self._dummy_hash: str | None = None
        self._dummy_lock = threading.Lock()
        self._active_workers = 0

    def _get_semaphore(self, loop: asyncio.AbstractEventLoop) -> asyncio.Semaphore:
        if self._semaphore is None or self._semaphore_loop is not loop:
            self._semaphore = asyncio.Semaphore(self._max_concurrency)
            self._semaphore_loop = loop
        return self._semaphore

    @property
    def active_workers(self) -> int:
        """Number of Argon2id executor tasks currently holding a concurrency permit."""
        return self._active_workers

    @property
    def max_concurrency(self) -> int:
        """Configured per-process Argon2id concurrency cap."""
        return self._max_concurrency

    def _retry_after_header(self, seconds: float) -> dict[str, str]:
        return {"Retry-After": str(max(1, math.ceil(seconds)))}

    async def _run_bounded(self, fn: Callable[[], T]) -> T:
        loop = asyncio.get_running_loop()
        semaphore = self._get_semaphore(loop)

        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=self._acquire_timeout)
        except TimeoutError as exc:
            logger.warning("Argon2 concurrency semaphore acquire timed out")
            raise AppError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "auth_service_busy",
                "Authentication service is temporarily busy. Please try again later.",
                headers=self._retry_after_header(self._acquire_timeout),
            ) from exc

        ctx = contextvars.copy_context()
        try:
            thread_future = loop.run_in_executor(None, ctx.run, fn)
        except RuntimeError as exc:
            semaphore.release()
            logger.warning("Argon2 executor unavailable during scheduling: %s", type(exc).__name__)
            raise AppError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "auth_service_busy",
                "Authentication service is temporarily unavailable. Please try again later.",
                headers=self._retry_after_header(self._acquire_timeout),
            ) from exc
        except Exception:
            semaphore.release()
            raise

        self._active_workers += 1

        def _on_thread_done(fut: asyncio.Future[T]) -> None:
            self._active_workers = max(0, self._active_workers - 1)
            if not fut.cancelled():
                _ = fut.exception()
            if not loop.is_closed():
                with contextlib.suppress(RuntimeError):
                    semaphore.release()

        thread_future.add_done_callback(_on_thread_done)

        try:
            return await asyncio.wait_for(
                asyncio.shield(thread_future),
                timeout=self._execution_timeout,
            )
        except TimeoutError as exc:
            logger.warning("Argon2 execution timed out; permit remains reserved until completion")
            raise AppError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "auth_service_busy",
                "Authentication service is temporarily busy. Please try again later.",
                headers=self._retry_after_header(self._acquire_timeout),
            ) from exc

    def _hash_sync(self, password: str) -> str:
        return self._hasher.hash(password)

    def _verify_sync(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def _dummy_verify_sync(self, password: str) -> bool:
        if self._dummy_hash is None:
            with self._dummy_lock:
                if self._dummy_hash is None:
                    self._dummy_hash = self._hasher.hash("tuneflow-dummy-timing-constant-password")
        return self._verify_sync(self._dummy_hash, password)

    async def hash_password(self, password: str) -> str:
        """Hash a password verbatim with Argon2id outside the asyncio event loop."""
        return await self._run_bounded(lambda: self._hash_sync(password))

    async def verify_password(self, password_hash: str, password: str) -> bool:
        """Verify a password verbatim against an Argon2id hash outside the event loop."""
        return await self._run_bounded(lambda: self._verify_sync(password_hash, password))

    async def verify_dummy_password(self, password: str) -> bool:
        """Execute a constant-cost dummy Argon2id verification to mitigate timing enumeration."""
        return await self._run_bounded(lambda: self._dummy_verify_sync(password))

    def check_needs_rehash(self, password_hash: str) -> bool:
        """Return True when stored Argon2id parameters differ from the configured baseline."""
        try:
            return self._hasher.check_needs_rehash(password_hash)
        except InvalidHashError:
            return True
