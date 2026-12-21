import asyncio
import json
import tracemalloc
from types import SimpleNamespace

from starlette.datastructures import Headers

from app.core.rate_limit import (
    SlidingWindowRateLimiter,
    build_rate_limit_busy_response,
    compute_account_rate_limit_key,
    compute_limiter_bucket_budgets,
    normalize_rate_limit_ip,
    resolve_client_ip,
)


def _make_request(
    peer_host: str | None,
    headers: list[tuple[str, str]] | None = None,
) -> SimpleNamespace:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or [])]
    return SimpleNamespace(
        client=SimpleNamespace(host=peer_host) if peer_host is not None else None,
        headers=Headers(raw=raw_headers),
    )


def test_resolve_client_ip_direct_and_spoof_resistance() -> None:
    trusted = ["127.0.0.1", "10.0.0.0/8"]

    # Direct untrusted client: no forwarding headers
    req = _make_request("198.51.100.10")
    assert resolve_client_ip(req, trusted) == "198.51.100.10"  # type: ignore[arg-type]

    # Untrusted peer sending spoofed X-Forwarded-For and Forwarded: must be ignored
    spoofed = _make_request(
        "198.51.100.10",
        [
            ("X-Forwarded-For", "203.0.113.55"),
            ("Forwarded", "for=203.0.113.55"),
        ],
    )
    assert resolve_client_ip(spoofed, trusted) == "198.51.100.10"  # type: ignore[arg-type]


def test_resolve_client_ip_trusted_proxies_right_to_left() -> None:
    trusted = ["127.0.0.1", "10.0.0.0/8"]

    # Single trusted proxy
    one_proxy = _make_request(
        "127.0.0.1",
        [("X-Forwarded-For", "203.0.113.9")],
    )
    assert resolve_client_ip(one_proxy, trusted) == "203.0.113.9"  # type: ignore[arg-type]

    # Multiple trusted proxies + attacker-injected leftmost IP:
    # Right-to-left skips 10.0.0.5 (trusted) and selects 203.0.113.9 (first untrusted).
    multi_proxy = _make_request(
        "127.0.0.1",
        [("X-Forwarded-For", "198.51.100.77, 203.0.113.9, 10.0.0.5")],
    )
    assert resolve_client_ip(multi_proxy, trusted) == "203.0.113.9"  # type: ignore[arg-type]

    # RFC 7239 Forwarded with IPv6 brackets and port
    fwd_v6 = _make_request(
        "127.0.0.1",
        [("Forwarded", 'for="[2001:db8::1]:4711";proto=https, for=10.1.2.3')],
    )
    assert resolve_client_ip(fwd_v6, trusted) == "2001:db8::1"  # type: ignore[arg-type]

    # All-trusted chain falls back to peer_ip
    all_trusted = _make_request(
        "127.0.0.1",
        [("X-Forwarded-For", "10.0.0.1, 10.0.0.2")],
    )
    assert resolve_client_ip(all_trusted, trusted) == "127.0.0.1"  # type: ignore[arg-type]


def test_resolve_client_ip_malformed_and_conflicting_headers() -> None:
    trusted = ["127.0.0.1"]

    malformed_xff = _make_request(
        "127.0.0.1",
        [("X-Forwarded-For", "203.0.113.9, not-an-ip")],
    )
    assert resolve_client_ip(malformed_xff, trusted) == "127.0.0.1"  # type: ignore[arg-type]

    malformed_fwd = _make_request(
        "127.0.0.1",
        [("Forwarded", "for=_obfuscated")],
    )
    assert resolve_client_ip(malformed_fwd, trusted) == "127.0.0.1"  # type: ignore[arg-type]

    conflicting = _make_request(
        "127.0.0.1",
        [
            ("X-Forwarded-For", "203.0.113.9"),
            ("Forwarded", "for=198.51.100.44"),
        ],
    )
    assert resolve_client_ip(conflicting, trusted) == "127.0.0.1"  # type: ignore[arg-type]

    matching = _make_request(
        "127.0.0.1",
        [
            ("X-Forwarded-For", "203.0.113.9"),
            ("Forwarded", "for=203.0.113.9"),
        ],
    )
    assert resolve_client_ip(matching, trusted) == "203.0.113.9"  # type: ignore[arg-type]


async def test_sliding_window_expiration_retry_after_and_cleanup() -> None:
    now = 100.0

    def fake_clock() -> float:
        return now

    limiter = SlidingWindowRateLimiter(
        max_requests=3,
        window_seconds=60,
        clock=fake_clock,
        prune_every=2,
    )

    assert (await limiter.check("1.2.3.4")).allowed is True
    now = 110.0
    assert (await limiter.check("1.2.3.4")).allowed is True
    now = 120.0
    assert (await limiter.check("1.2.3.4")).allowed is True

    # 4th request at t=120s is blocked; oldest entry at t=100s expires at t=160s -> Retry-After=40
    blocked = await limiter.check("1.2.3.4")
    assert blocked.allowed is False
    assert blocked.retry_after_seconds == 40

    # Advance past t=160s -> oldest entry expires, request succeeds
    now = 160.1
    assert (await limiter.check("1.2.3.4")).allowed is True

    # Advance well past window and trigger pruning from another IP -> stale bucket removed
    now = 300.0
    await limiter.check("5.6.7.8")
    await limiter.check("5.6.7.8")
    assert limiter.active_bucket_count == 1


async def test_sliding_window_concurrent_burst_enforces_exact_limit() -> None:
    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60)
    results = await asyncio.gather(*(limiter.check("203.0.113.1") for _ in range(12)))
    allowed_count = sum(1 for r in results if r.allowed)
    blocked_count = sum(1 for r in results if not r.allowed)
    assert allowed_count == 5
    assert blocked_count == 7


def test_normalize_rate_limit_ip_ipv4_ipv6_and_loopback() -> None:
    assert normalize_rate_limit_ip("203.0.113.10") == "203.0.113.10"
    assert normalize_rate_limit_ip("203.0.113.11") == "203.0.113.11"
    assert normalize_rate_limit_ip("203.0.113.10") != normalize_rate_limit_ip("203.0.113.11")
    assert normalize_rate_limit_ip("::1") == "::1"
    assert normalize_rate_limit_ip("0:0:0:0:0:0:0:1") == "::1"
    assert normalize_rate_limit_ip("127.0.0.1") == "127.0.0.1"
    assert normalize_rate_limit_ip("::ffff:192.0.2.5") == "192.0.2.5"
    assert normalize_rate_limit_ip("::ffff:c000:0205") == "192.0.2.5"
    assert normalize_rate_limit_ip("::ffff:192.0.2.6") == "192.0.2.6"
    assert normalize_rate_limit_ip("2001:db8:abcd:1234::1") == "2001:db8:abcd:1234::/64"
    assert normalize_rate_limit_ip("2001:db8:abcd:1234:ffff::99") == "2001:db8:abcd:1234::/64"
    assert (
        normalize_rate_limit_ip(" 2001:0DB8:ABCD:1234:0000:0000:0000:0002 ")
        == "2001:db8:abcd:1234::/64"
    )
    assert normalize_rate_limit_ip("2001:db8:abcd:1235::1") == "2001:db8:abcd:1235::/64"
    assert normalize_rate_limit_ip("2001:db8:abcd:1234::1") != normalize_rate_limit_ip(
        "2001:db8:abcd:1235::1"
    )
    assert normalize_rate_limit_ip("unknown") == "unknown"


def test_compute_account_rate_limit_key_hides_plaintext_email() -> None:
    k1 = compute_account_rate_limit_key(
        client_ip="203.0.113.10",
        normalized_email="alice@example.com",
        secret="secret-key-one-123456789012345678",
    )
    k2 = compute_account_rate_limit_key(
        client_ip="203.0.113.10",
        normalized_email="alice@example.com",
        secret="secret-key-two-123456789012345678",
    )
    assert "alice@example.com" not in k1
    assert k1 != k2
    assert k1.startswith("login:ip_acct:203.0.113.10:")


async def test_sliding_window_max_buckets_preserves_active_buckets_and_recovers() -> None:
    now = 500.0
    limiter = SlidingWindowRateLimiter(
        max_requests=2,
        window_seconds=60,
        clock=lambda: now,
        prune_every=100,
        max_buckets=3,
    )

    # Fill 3 active buckets; abuse ip1 to trigger 429 limit
    assert (await limiter.check("ip1")).allowed is True
    assert (await limiter.check("ip1")).allowed is True
    assert (await limiter.check("ip2")).allowed is True
    assert (await limiter.check("ip3")).allowed is True
    assert limiter.active_bucket_count == 3

    # Unseen ip4 hits capacity -> fails closed (capacity_exhausted=True) WITHOUT evicting ip1..ip3
    exhausted = await limiter.check("ip4")
    assert exhausted.allowed is False
    assert exhausted.capacity_exhausted is True
    assert exhausted.retry_after_seconds == 60
    assert limiter.active_bucket_count == 3

    # Existing abused ip1 MUST still be throttled (429, capacity_exhausted=False)
    ip1_again = await limiter.check("ip1")
    assert ip1_again.allowed is False
    assert ip1_again.capacity_exhausted is False

    # Advance past 60s window -> stale buckets prune cleanly and ip4 succeeds
    now = 561.0
    recovered = await limiter.check("ip4")
    assert recovered.allowed is True
    assert recovered.capacity_exhausted is False
    assert limiter.active_bucket_count == 1


async def test_aggregate_bucket_budget_and_memory_footprint() -> None:
    budgets = compute_limiter_bucket_budgets(20_000)
    assert set(budgets.keys()) == {
        "login_ip",
        "login_acct",
        "register_ip",
        "logout_ip",
        "csrf_ip",
        "playback_ip",
        "playback_events",
    }
    assert sum(budgets.values()) == 20_000
    assert budgets == {
        "login_ip": 3600,
        "login_acct": 5600,
        "register_ip": 2800,
        "logout_ip": 1000,
        "csrf_ip": 2800,
        "playback_ip": 2600,
        "playback_events": 1600,
    }

    limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60, max_buckets=1000)
    tracemalloc.start()
    try:
        for i in range(1000):
            await limiter.check(f"login:ip:198.51.{i // 256}.{i % 256}")
        current_bytes, _peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    # Verify per-bucket memory stays bounded so 20,000 aggregate buckets stay << 100 MiB headroom
    projected_20k_mib = (current_bytes * 20) / (1024 * 1024)
    assert projected_20k_mib < 50.0


def test_build_rate_limit_busy_response_default_and_custom() -> None:
    default_resp = build_rate_limit_busy_response(12)
    assert default_resp.status_code == 503
    assert default_resp.headers["Retry-After"] == "12"
    default_body = json.loads(default_resp.body)
    assert default_body["error"]["code"] == "auth_service_busy"
    assert (
        default_body["error"]["message"]
        == "Authentication service is temporarily busy. Please try again later."
    )

    custom_resp = build_rate_limit_busy_response(
        0,
        code="playback_service_busy",
        message="Playback service is temporarily busy. Please try again later.",
    )
    assert custom_resp.status_code == 503
    assert custom_resp.headers["Retry-After"] == "1"
    custom_body = json.loads(custom_resp.body)
    assert custom_body["error"]["code"] == "playback_service_busy"
    assert (
        custom_body["error"]["message"]
        == "Playback service is temporarily busy. Please try again later."
    )
