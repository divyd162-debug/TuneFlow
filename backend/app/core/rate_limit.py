"""Trusted-proxy-aware sliding-window rate limiter.

Note on MVP deployment:
    Counters are stored in process memory (`dict` + `asyncio.Lock`). This
    provides accurate per-process rate limiting for a single-worker deployment
    (`uvicorn --workers 1`), but does NOT share state across multiple worker
    processes. Distributed Redis-backed rate limiting is deferred until
    horizontal scaling.
"""

import asyncio
import ipaddress
import math
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.errors import build_error_response

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Result of a rate-limit check."""

    allowed: bool
    retry_after_seconds: int = 0


def build_rate_limit_response(retry_after_seconds: int) -> JSONResponse:
    """Build a 429 Too Many Requests response with TuneFlow error JSON and Retry-After."""
    response = build_error_response(
        429,
        "rate_limit_exceeded",
        "Rate limit exceeded. Please try again later.",
    )
    response.headers["Retry-After"] = str(max(1, retry_after_seconds))
    return response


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
    """Concurrency-safe, in-memory per-IP sliding-window rate limiter."""

    def __init__(
        self,
        max_requests: int = 30,
        window_seconds: int = 60,
        clock: Callable[[], float] = time.monotonic,
        prune_every: int = 128,
    ) -> None:
        if max_requests <= 0:
            raise ValueError("max_requests must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")

        self.max_requests = max_requests
        self.window_seconds = window_seconds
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

    async def check(self, client_key: str) -> RateLimitDecision:
        """Record a request for `client_key` if under limit, or return Retry-After."""
        now = self._clock()
        cutoff = now - self.window_seconds

        async with self._lock:
            self._checks_since_prune += 1
            if self._checks_since_prune >= self._prune_every:
                self._prune_stale_buckets(cutoff)
                self._checks_since_prune = 0

            bucket = self._buckets.get(client_key)
            if bucket is None:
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
