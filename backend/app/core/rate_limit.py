"""Trusted-proxy-aware sliding-window rate limiter.

Note on MVP deployment:
    Counters are stored in process memory (`dict` + `asyncio.Lock`). This
    provides accurate per-process rate limiting for a single-worker deployment
    (`uvicorn --workers 1`), but does NOT share state across multiple worker
    processes. Distributed Redis-backed rate limiting is deferred until
    horizontal scaling.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import math
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from fastapi import Request, status
from fastapi.responses import JSONResponse

from app.core.errors import build_error_response

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
DEFAULT_MAX_BUCKETS = 4000


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Result of a rate-limit check."""

    allowed: bool
    retry_after_seconds: int = 0
    capacity_exhausted: bool = False


def build_rate_limit_response(retry_after_seconds: int) -> JSONResponse:
    """Build a 429 Too Many Requests response with TuneFlow error JSON and Retry-After."""
    response = build_error_response(
        429,
        "rate_limit_exceeded",
        "Rate limit exceeded. Please try again later.",
    )
    response.headers["Retry-After"] = str(max(1, retry_after_seconds))
    return response


def build_rate_limit_busy_response(
    retry_after_seconds: int,
    *,
    code: str = "auth_service_busy",
    message: str = "Authentication service is temporarily busy. Please try again later.",
) -> JSONResponse:
    """Build a 503 Service Unavailable response when rate-limiter capacity is exhausted."""
    response = build_error_response(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        code,
        message,
    )
    response.headers["Retry-After"] = str(max(1, retry_after_seconds))
    return response


def normalize_rate_limit_ip(raw_ip: str) -> str:
    """Normalize client IP for rate-limit buckets: IPv4 /32, ::1 exact, IPv6 /64."""
    stripped = raw_ip.strip()
    if not stripped or stripped == "unknown":
        return "unknown"
    try:
        ip_obj = ipaddress.ip_address(stripped)
    except ValueError:
        return "unknown"

    if isinstance(ip_obj, ipaddress.IPv4Address):
        return str(ip_obj)
    if ip_obj.ipv4_mapped is not None:
        return str(ip_obj.ipv4_mapped)
    if ip_obj.is_loopback:
        return "::1"

    subnet = ipaddress.IPv6Network(f"{ip_obj}/64", strict=False)
    return f"{subnet.network_address}/64"


def compute_account_rate_limit_key(
    *,
    client_ip: str,
    normalized_email: str,
    secret: str,
) -> str:
    """Derive a privacy-preserving IP + HMAC-SHA256 email rate-limit bucket key."""
    digest = hmac.new(
        secret.encode("utf-8"),
        normalized_email.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:24]
    return f"login:ip_acct:{client_ip}:{digest}"


def compute_limiter_bucket_budgets(total_buckets: int) -> dict[str, int]:
    """Partition aggregate worker bucket capacity cleanly across all limiters."""
    weights = {
        "login_ip": 0.18,
        "login_acct": 0.28,
        "register_ip": 0.14,
        "logout_ip": 0.05,
        "csrf_ip": 0.14,
        "playback_ip": 0.13,
        "playback_events": 0.08,
    }
    budgets = {name: max(1, int(total_buckets * weight)) for name, weight in weights.items()}
    remainder = total_buckets - sum(budgets.values())
    if remainder > 0:
        budgets["login_acct"] += remainder
    return budgets


def _parse_trusted_networks(entries: Sequence[str]) -> list[IPNetwork]:
    networks: list[IPNetwork] = []
    for entry in entries:
        stripped = entry.strip()
        if not stripped:
            continue
        try:
            networks.append(ipaddress.ip_network(stripped, strict=False))
        except ValueError:
            continue
    return networks


def _is_trusted(ip_obj: IPAddress, networks: Sequence[IPNetwork]) -> bool:
    return any(ip_obj in net for net in networks)


def _strip_forwarded_for_token(raw_token: str) -> str:
    """Normalize an RFC 7239 Forwarded `for=` value by stripping quotes, brackets, and port."""
    token = raw_token.strip()
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        token = token[1:-1].strip()
    if token.startswith("["):
        closing = token.find("]")
        if closing != -1:
            return token[1:closing].strip()
    if token.count(":") == 1:
        host, maybe_port = token.split(":", 1)
        if maybe_port.isdigit():
            return host.strip()
    return token


def _parse_xff_chain(headers: Sequence[str]) -> list[IPAddress] | None:
    """Parse X-Forwarded-For headers into validated IPs; return None if malformed."""
    chain: list[IPAddress] = []
    for header in headers:
        for part in header.split(","):
            token = part.strip()
            if not token:
                continue
            try:
                chain.append(ipaddress.ip_address(token))
            except ValueError:
                return None
    return chain


def _parse_forwarded_chain(headers: Sequence[str]) -> list[IPAddress] | None:
    """Parse RFC 7239 Forwarded headers into validated IPs; return None if malformed."""
    chain: list[IPAddress] = []
    for header in headers:
        for entry in header.split(","):
            entry_stripped = entry.strip()
            if not entry_stripped:
                continue
            for_value: str | None = None
            for param in entry_stripped.split(";"):
                key, sep, val = param.partition("=")
                if sep and key.strip().lower() == "for":
                    for_value = _strip_forwarded_for_token(val)
                    break
            if not for_value:
                return None
            try:
                chain.append(ipaddress.ip_address(for_value))
            except ValueError:
                return None
    return chain


def _walk_right_to_left(
    chain: Sequence[IPAddress],
    trusted_networks: Sequence[IPNetwork],
    peer_ip: IPAddress,
) -> IPAddress:
    """Walk a proxy chain right-to-left and return the first untrusted client IP."""
    for ip_obj in reversed(chain):
        if not _is_trusted(ip_obj, trusted_networks):
            return ip_obj
    return peer_ip


def resolve_client_ip(request: Request, trusted_proxy_ips: Sequence[str]) -> str:
    """Resolve the real client IP using right-to-left trusted-proxy validation.

    Security rules:
    1. Only inspect forwarding headers if `request.client.host` is in `trusted_proxy_ips`.
    2. Validate every forwarding IP token; malformed tokens fall back to `peer_ip`.
    3. If both `Forwarded` and `X-Forwarded-For` are present and disagree, fall back to `peer_ip`.
    4. Walk right-to-left skipping trusted proxies to select the first untrusted address.
    """
    peer_raw = request.client.host if request.client else None
    if not peer_raw:
        return "unknown"

    try:
        peer_ip = ipaddress.ip_address(peer_raw.strip())
    except ValueError:
        return "unknown"

    trusted_networks = _parse_trusted_networks(trusted_proxy_ips)
    if not _is_trusted(peer_ip, trusted_networks):
        return str(peer_ip)

    xff_headers = [h for h in request.headers.getlist("x-forwarded-for") if h.strip()]
    fwd_headers = [h for h in request.headers.getlist("forwarded") if h.strip()]

    if not xff_headers and not fwd_headers:
        return str(peer_ip)

    xff_resolved: IPAddress | None = None
    if xff_headers:
        xff_chain = _parse_xff_chain(xff_headers)
        if xff_chain is None or not xff_chain:
            return str(peer_ip)
        xff_resolved = _walk_right_to_left(xff_chain, trusted_networks, peer_ip)

    fwd_resolved: IPAddress | None = None
    if fwd_headers:
        fwd_chain = _parse_forwarded_chain(fwd_headers)
        if fwd_chain is None or not fwd_chain:
            return str(peer_ip)
        fwd_resolved = _walk_right_to_left(fwd_chain, trusted_networks, peer_ip)

    if xff_resolved is not None and fwd_resolved is not None:
        if xff_resolved != fwd_resolved:
            return str(peer_ip)
        return str(xff_resolved)

    return str(xff_resolved if xff_resolved is not None else fwd_resolved)


class SlidingWindowRateLimiter:
    """Concurrency-safe, bounded-memory sliding-window rate limiter."""

    def __init__(
        self,
        max_requests: int = 30,
        window_seconds: int = 60,
        clock: Callable[[], float] = time.monotonic,
        prune_every: int = 128,
        max_buckets: int = DEFAULT_MAX_BUCKETS,
    ) -> None:
        if max_requests <= 0:
            raise ValueError("max_requests must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if max_buckets <= 0:
            raise ValueError("max_buckets must be positive")

        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_buckets = max_buckets
        self._clock = clock
        self._prune_every = max(1, prune_every)
        self._checks_since_prune = 0
        self._buckets: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    def _evict_expired(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _prune_stale_buckets(self, cutoff: float) -> None:
        stale_keys: list[str] = []
        for key, bucket in self._buckets.items():
            self._evict_expired(bucket, cutoff)
            if not bucket:
                stale_keys.append(key)
        for key in stale_keys:
            del self._buckets[key]

    def _earliest_expiry_retry_after(self, now: float) -> int:
        earliest_retry = self.window_seconds
        for bucket in self._buckets.values():
            if bucket:
                wait_seconds = math.ceil((bucket[0] + self.window_seconds) - now)
                if wait_seconds < earliest_retry:
                    earliest_retry = wait_seconds
        return max(1, min(self.window_seconds, earliest_retry))

    async def check(self, client_key: str) -> RateLimitDecision:
        """Record a request for `client_key`, enforce active limits, or fail closed on capacity."""
        now = self._clock()
        cutoff = now - self.window_seconds

        async with self._lock:
            self._checks_since_prune += 1
            if self._checks_since_prune >= self._prune_every:
                self._prune_stale_buckets(cutoff)
                self._checks_since_prune = 0

            bucket = self._buckets.get(client_key)
            if bucket is None:
                if len(self._buckets) >= self.max_buckets:
                    self._prune_stale_buckets(cutoff)
                    if len(self._buckets) >= self.max_buckets:
                        # Never evict active buckets for unseen keys; fail closed cleanly.
                        return RateLimitDecision(
                            allowed=False,
                            retry_after_seconds=self._earliest_expiry_retry_after(now),
                            capacity_exhausted=True,
                        )
                bucket = deque()
                self._buckets[client_key] = bucket
            else:
                self._evict_expired(bucket, cutoff)

            if len(bucket) >= self.max_requests:
                oldest = bucket[0]
                retry_after = max(1, math.ceil((oldest + self.window_seconds) - now))
                return RateLimitDecision(allowed=False, retry_after_seconds=retry_after)

            bucket.append(now)
            return RateLimitDecision(allowed=True, retry_after_seconds=0)

    @property
    def active_bucket_count(self) -> int:
        """Return the number of tracked client IP buckets (primarily for testing)."""
        return len(self._buckets)
