import asyncio
import contextlib
import contextvars
import hashlib
import hmac
import logging
import math
import re
import secrets
import threading
import time
from collections.abc import Callable
from typing import Literal, TypeVar
from urllib.parse import urlsplit

import argon2
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Request, Response, status

from app.core.errors import AppError

logger = logging.getLogger(__name__)

T = TypeVar("T")

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
CSRF_PREAUTH_CTX: Literal["p"] = "p"
CSRF_SESSION_CTX: Literal["s"] = "s"
CSRF_BOOTSTRAP_MIN_REMAINING_SECONDS = 60
_PREAUTH_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")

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


def normalize_origin(raw_url: str, *, allow_path: bool = False) -> str:
    """Normalize an HTTP/HTTPS origin to lowercase `scheme://host[:port]`."""
    stripped = raw_url.strip()
    if not stripped or stripped.lower() == "null":
        return "null"
    if any(ch.isspace() for ch in stripped):
        return "invalid"

    parsed = urlsplit(stripped)
    scheme = parsed.scheme.lower()
    if (
        scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
    ):
        return "invalid"
    if not allow_path and (parsed.path or parsed.query or parsed.fragment):
        return "invalid"
    return f"{scheme}://{parsed.netloc.lower()}"


def validate_origin_and_referer(request: Request, frontend_origin: str) -> None:
    """Enforce Origin/Referer matching `frontend_origin` when present; reject `Origin: null`."""
    expected = normalize_origin(frontend_origin, allow_path=False)
    origin_header = request.headers.get("origin")
    if origin_header is not None:
        if normalize_origin(origin_header, allow_path=False) != expected:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "origin_not_allowed",
                "Untrusted request origin",
            )
        return

    referer_header = request.headers.get("referer")
    if referer_header is not None and normalize_origin(referer_header, allow_path=True) != expected:
        raise AppError(
            status.HTTP_403_FORBIDDEN,
            "origin_not_allowed",
            "Untrusted request referer",
        )


def detect_duplicate_cookies(request: Request, protected_names: set[str]) -> set[str]:
    """Scan raw Cookie headers before dict parsing to detect duplicate security cookies."""
    counts: dict[str, int] = {}
    for raw_header in request.headers.getlist("cookie"):
        for segment in raw_header.split(";"):
            cleaned = segment.strip()
            if not cleaned:
                continue
            name, sep, _value = cleaned.partition("=")
            if not sep:
                continue
            cookie_name = name.strip()
            if cookie_name in protected_names:
                counts[cookie_name] = counts.get(cookie_name, 0) + 1
    return {name for name, count in counts.items() if count > 1}


def generate_session_token() -> str:
    """Generate an opaque cryptographically random token with 256 bits of entropy."""
    return secrets.token_urlsafe(32)


def hash_session_token(raw_token: str) -> str:
    """Return the 64-character SHA-256 hex digest of a session token."""
    return hashlib.sha256(raw_token.encode("ascii")).hexdigest()


def _set_host_only_cookie(
    response: Response,
    *,
    cookie_name: str,
    value: str,
    max_age_seconds: int,
    secure: bool,
) -> None:
    response.set_cookie(
        key=cookie_name,
        value=value,
        max_age=max_age_seconds,
        path="/",
        domain=None,
        secure=secure,
        httponly=True,
        samesite="lax",
    )


def _clear_host_only_cookie(
    response: Response,
    *,
    cookie_name: str,
    secure: bool,
) -> None:
    response.delete_cookie(
        key=cookie_name,
        path="/",
        domain=None,
        secure=secure,
        httponly=True,
        samesite="lax",
    )


def set_session_cookie(
    response: Response,
    *,
    cookie_name: str,
    raw_token: str,
    max_age_seconds: int,
    secure: bool,
) -> None:
    """Set the HttpOnly host-only session cookie with TuneFlow security attributes."""
    _set_host_only_cookie(
        response,
        cookie_name=cookie_name,
        value=raw_token,
        max_age_seconds=max_age_seconds,
        secure=secure,
    )


def clear_session_cookie(
    response: Response,
    *,
    cookie_name: str,
    secure: bool,
) -> None:
    """Clear the session cookie using matching Path/SameSite/Secure/HttpOnly attributes."""
    _clear_host_only_cookie(response, cookie_name=cookie_name, secure=secure)


def set_csrf_cookie(
    response: Response,
    *,
    cookie_name: str,
    token: str,
    max_age_seconds: int,
    secure: bool,
) -> None:
    """Set the signed host-only HttpOnly Double-Submit CSRF cookie."""
    _set_host_only_cookie(
        response,
        cookie_name=cookie_name,
        value=token,
        max_age_seconds=max_age_seconds,
        secure=secure,
    )


def clear_csrf_cookie(
    response: Response,
    *,
    cookie_name: str,
    secure: bool,
) -> None:
    """Clear the CSRF cookie using matching host-only attributes."""
    _clear_host_only_cookie(response, cookie_name=cookie_name, secure=secure)


def set_preauth_nonce_cookie(
    response: Response,
    *,
    cookie_name: str,
    nonce: str,
    max_age_seconds: int,
    secure: bool,
) -> None:
    """Set the host-only HttpOnly pre-authentication CSRF binding nonce cookie."""
    _set_host_only_cookie(
        response,
        cookie_name=cookie_name,
        value=nonce,
        max_age_seconds=max_age_seconds,
        secure=secure,
    )


def clear_preauth_nonce_cookie(
    response: Response,
    *,
    cookie_name: str,
    secure: bool,
) -> None:
    """Clear the pre-authentication CSRF binding nonce cookie."""
    _clear_host_only_cookie(response, cookie_name=cookie_name, secure=secure)


class CsrfService:
    """HMAC-SHA256 signed context-bound Double-Submit CSRF token engine."""

    def __init__(
        self,
        *,
        secret: str,
        ttl_seconds: int = 3600,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not secret:
            raise ValueError("CSRF secret must not be empty")
        if ttl_seconds <= 0:
            raise ValueError("CSRF ttl_seconds must be positive")
        self._secret_bytes = secret.encode("utf-8")
        self._ttl_seconds = ttl_seconds
        self._clock = clock

    @staticmethod
    def generate_preauth_nonce() -> str:
        """Generate a 128-bit URL-safe pre-authentication binding nonce."""
        return secrets.token_urlsafe(16)

    @staticmethod
    def is_valid_preauth_nonce(nonce: str | None) -> bool:
        """Verify structural validity of a pre-auth nonce cookie value."""
        return bool(nonce and _PREAUTH_NONCE_RE.fullmatch(nonce))

    def _compute_ctx_mac(self, ctx_type: Literal["p", "s"], context_id: str) -> str:
        msg = f"{ctx_type}:{context_id}".encode()
        return hmac.new(self._secret_bytes, msg, hashlib.sha256).hexdigest()

    def _sign(self, payload: str) -> str:
        return hmac.new(self._secret_bytes, payload.encode("ascii"), hashlib.sha256).hexdigest()

    def mint_preauth_token(self, nonce: str) -> str:
        """Issue an HMAC-SHA256 CSRF token bound to an anonymous pre-auth nonce."""
        return self._mint_token(ctx_type=CSRF_PREAUTH_CTX, context_id=nonce)

    def mint_session_token(self, session_id: str) -> str:
        """Issue an HMAC-SHA256 CSRF token bound to an authenticated server session ID."""
        return self._mint_token(ctx_type=CSRF_SESSION_CTX, context_id=session_id)

    def _mint_token(self, *, ctx_type: Literal["p", "s"], context_id: str) -> str:
        exp_unix = int(self._clock()) + self._ttl_seconds
        jti = secrets.token_urlsafe(12)
        ctx_mac = self._compute_ctx_mac(ctx_type, context_id)
        payload = f"v1.{ctx_type}.{exp_unix}.{jti}.{ctx_mac}"
        sig = self._sign(payload)
        return f"{payload}.{sig}"

    def verify_signature_and_expiry(
        self,
        token: str | None,
        *,
        min_remaining_seconds: int = 0,
    ) -> bool:
        """Verify structural validity, HMAC signature, and expiration before DB lookups."""
        if not token or len(token) > 512 or not token.isascii():
            return False

        parts = token.split(".")
        if len(parts) != 6:
            return False

        version, ctx_type, exp_str, jti, ctx_mac, sig = parts
        if version != "v1" or ctx_type not in {"p", "s"} or not jti or not exp_str.isdigit():
            return False

        payload = f"{version}.{ctx_type}.{exp_str}.{jti}.{ctx_mac}"
        expected_sig = self._sign(payload)
        if not hmac.compare_digest(sig, expected_sig):
            return False

        return int(exp_str) > int(self._clock()) + min_remaining_seconds

    def verify_token(
        self,
        token: str | None,
        *,
        expected_ctx_type: Literal["p", "s"],
        context_id: str,
        min_remaining_seconds: int = 0,
    ) -> bool:
        """Verify token format, HMAC signature, expiration, and context binding."""
        if not context_id or not self.verify_signature_and_expiry(
            token, min_remaining_seconds=min_remaining_seconds
        ):
            return False

        assert token is not None
        parts = token.split(".")
        ctx_type, ctx_mac = parts[1], parts[4]
        if not hmac.compare_digest(ctx_type, expected_ctx_type):
            return False

        expected_ctx_mac = self._compute_ctx_mac(expected_ctx_type, context_id)
        return hmac.compare_digest(ctx_mac, expected_ctx_mac)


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
