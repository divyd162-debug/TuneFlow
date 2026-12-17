import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from scripts.seed import _id, seed_catalog

TEST_SECRET = "0123456789abcdef" * 4


@pytest.fixture()
def playback_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    media_root = tmp_path / "media"
    demo_dir = media_root / "demo"
    demo_dir.mkdir(parents=True)
    # Create valid non-empty audio file for published track 1 and archived track 9
    (demo_dir / "glass-skyline.mp3").write_bytes(b"ID3" + b"\x00" * 2045)
    (demo_dir / "quiet-orbit-archived.mp3").write_bytes(b"ID3" + b"\x00" * 512)

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LOCAL_MEDIA_ROOT", str(media_root))
    monkeypatch.setenv("MEDIA_SIGNING_SECRET", TEST_SECRET)
    monkeypatch.setenv("MEDIA_URL_TTL_SECONDS", "600")
    monkeypatch.setenv("PLAYBACK_RATE_LIMIT_PER_MINUTE", "30")
    monkeypatch.setenv("FRONTEND_ORIGIN", "http://localhost:5173")
    get_settings.cache_clear()
    try:
        yield media_root
    finally:
        get_settings.cache_clear()


async def test_playback_url_published_track_succeeds_and_streams(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_env: Path,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    track_id = _id("track:1")

    before = datetime.now(UTC)
    resp = await db_client.post(
        f"/api/v1/tracks/{track_id}/playback-url",
        headers={
            "Origin": "http://localhost:5173",
            "Content-Type": "application/json",
        },
        content=b"{}",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["track_id"] == str(track_id)
    assert body["content_type"] == "audio/mpeg"
    assert body["duration_ms"] == 214000
    assert str(playback_env) not in body["url"]
    assert "/api/v1/media/stream?" in body["url"]

    expires_at = datetime.fromisoformat(body["expires_at"])
    ttl_delta = (expires_at - before).total_seconds()
    assert 590 <= ttl_delta <= 610

    # Verify the returned signed URL actually streams audio bytes
    stream_resp = await db_client.get(body["url"])
    assert stream_resp.status_code == 200
    assert len(stream_resp.content) == 2048


async def test_playback_url_visibility_and_missing_media(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_env: Path,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    headers = {"Content-Type": "application/json"}

    # Draft track -> 404
    draft_resp = await db_client.post(
        f"/api/v1/tracks/{_id('track:10-draft')}/playback-url",
        headers=headers,
    )
    assert draft_resp.status_code == 404

    # Archived track -> 404
    archived_resp = await db_client.post(
        f"/api/v1/tracks/{_id('track:9-archived')}/playback-url",
        headers=headers,
    )
    assert archived_resp.status_code == 404

    # Unknown UUID -> 404
    unknown_resp = await db_client.post(
        f"/api/v1/tracks/{uuid.uuid4()}/playback-url",
        headers=headers,
    )
    assert unknown_resp.status_code == 404

    # Published track 2 whose MP3 file is missing on disk -> 404 without path leak
    missing_media_resp = await db_client.post(
        f"/api/v1/tracks/{_id('track:2')}/playback-url",
        headers=headers,
    )
    assert missing_media_resp.status_code == 404
    assert missing_media_resp.json()["error"]["code"] == "media_not_found"
    assert str(playback_env) not in missing_media_resp.text


async def test_playback_url_origin_referer_and_content_type_validation(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_env: Path,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    endpoint = f"/api/v1/tracks/{_id('track:1')}/playback-url"

    # Both Origin and Referer missing -> allowed (non-browser API clients)
    assert (
        await db_client.post(endpoint, headers={"Content-Type": "application/json"})
    ).status_code == 200

    # Valid Referer when Origin is absent -> allowed
    assert (
        await db_client.post(
            endpoint,
            headers={
                "Content-Type": "application/json",
                "Referer": "http://localhost:5173/album/123",
            },
        )
    ).status_code == 200

    # Untrusted Origin -> 403
    bad_origin = await db_client.post(
        endpoint,
        headers={
            "Content-Type": "application/json",
            "Origin": "https://evil.example.com",
        },
    )
    assert bad_origin.status_code == 403

    # Origin: null -> 403
    null_origin = await db_client.post(
        endpoint,
        headers={
            "Content-Type": "application/json",
            "Origin": "null",
        },
    )
    assert null_origin.status_code == 403

    # Untrusted Referer -> 403
    bad_referer = await db_client.post(
        endpoint,
        headers={
            "Content-Type": "application/json",
            "Referer": "https://evil.example.com/page",
        },
    )
    assert bad_referer.status_code == 403


async def test_playback_url_body_and_content_type_rules(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_env: Path,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    endpoint = f"/api/v1/tracks/{_id('track:1')}/playback-url"

    # Non-JSON Content-Type -> 415
    assert (
        await db_client.post(endpoint, headers={"Content-Type": "text/plain"}, content=b"{}")
    ).status_code == 415

    # Malformed JSON -> 400
    assert (
        await db_client.post(
            endpoint,
            headers={"Content-Type": "application/json"},
            content=b"{bad-json",
        )
    ).status_code == 400

    # Non-empty JSON object or array -> 422
    assert (
        await db_client.post(
            endpoint,
            headers={"Content-Type": "application/json"},
            content=b'{"extra": 1}',
        )
    ).status_code == 422
    assert (
        await db_client.post(
            endpoint,
            headers={"Content-Type": "application/json"},
            content=b"[]",
        )
    ).status_code == 422


async def test_playback_url_rate_limit_returns_429_with_retry_after(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PLAYBACK_RATE_LIMIT_PER_MINUTE", "3")
    get_settings.cache_clear()
    await seed_catalog(db_session, verify_media=False)
    endpoint = f"/api/v1/tracks/{_id('track:1')}/playback-url"
    headers = {"Content-Type": "application/json"}

    # Limit is set to 3 for this test
    for _ in range(3):
        resp = await db_client.post(endpoint, headers=headers)
        assert resp.status_code == 200

    limited = await db_client.post(endpoint, headers=headers)
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    assert limited.json()["error"]["code"] == "rate_limit_exceeded"


async def test_playback_url_rate_limit_groups_ipv6_by_64_and_isolates_prefixes(
    app: FastAPI,
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PLAYBACK_RATE_LIMIT_PER_MINUTE", "2")
    get_settings.cache_clear()
    await seed_catalog(db_session, verify_media=False)
    endpoint = f"/api/v1/tracks/{_id('track:1')}/playback-url"
    base_headers = {"Content-Type": "application/json"}

    # Two distinct IPv6 addresses in the same /64 consume the same bucket
    for addr in ("2001:db8:abcd:1234::1", "2001:db8:abcd:1234:ffff::99"):
        resp = await db_client.post(
            endpoint,
            headers={**base_headers, "X-Forwarded-For": addr},
        )
        assert resp.status_code == 200

    # A third address in the same /64 is rate-limited
    limited = await db_client.post(
        endpoint,
        headers={**base_headers, "X-Forwarded-For": "2001:db8:abcd:1234:1:2:3:4"},
    )
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    assert limited.json()["error"]["code"] == "rate_limit_exceeded"

    # A different /64 network gets an independent bucket
    other_prefix = await db_client.post(
        endpoint,
        headers={**base_headers, "X-Forwarded-For": "2001:db8:abcd:1235::1"},
    )
    assert other_prefix.status_code == 200

    buckets = app.state.playback_rate_limiter._buckets
    assert "2001:db8:abcd:1234::/64" in buckets
    assert "2001:db8:abcd:1235::/64" in buckets
    assert "2001:db8:abcd:1234::1" not in buckets


async def test_playback_url_rate_limit_preserves_ipv4_mapped_loopback_and_proxy_rules(
    app: FastAPI,
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PLAYBACK_RATE_LIMIT_PER_MINUTE", "2")
    get_settings.cache_clear()
    await seed_catalog(db_session, verify_media=False)
    endpoint = f"/api/v1/tracks/{_id('track:1')}/playback-url"
    base_headers = {"Content-Type": "application/json"}

    # IPv4 /32 consumption + IPv4-mapped IPv6 unmapping to the same IPv4 bucket
    for _ in range(2):
        ok_v4 = await db_client.post(
            endpoint,
            headers={**base_headers, "X-Forwarded-For": "203.0.113.10"},
        )
        assert ok_v4.status_code == 200

    mapped_blocked = await db_client.post(
        endpoint,
        headers={**base_headers, "X-Forwarded-For": "::ffff:203.0.113.10"},
    )
    assert mapped_blocked.status_code == 429

    # Neighbor IPv4 in the same /24 stays separate (/32)
    neighbor_v4 = await db_client.post(
        endpoint,
        headers={**base_headers, "X-Forwarded-For": "203.0.113.11"},
    )
    assert neighbor_v4.status_code == 200

    # Loopback ::1 retains exact loopback key (shares neither with ::/64 nor 127.0.0.1)
    loopback_transport = httpx.ASGITransport(app=app, client=("::1", 54321))
    async with httpx.AsyncClient(transport=loopback_transport, base_url="http://testserver") as lc:
        for _ in range(2):
            assert (await lc.post(endpoint, headers=base_headers)).status_code == 200
        assert (await lc.post(endpoint, headers=base_headers)).status_code == 429

    # Untrusted peer cannot spoof X-Forwarded-For across IPv6 prefixes
    untrusted_transport = httpx.ASGITransport(app=app, client=("198.51.100.55", 54321))
    async with httpx.AsyncClient(transport=untrusted_transport, base_url="http://testserver") as uc:
        for idx in range(2):
            r = await uc.post(
                endpoint,
                headers={**base_headers, "X-Forwarded-For": f"2001:db8:dead:beef::{idx + 1}"},
            )
            assert r.status_code == 200
        spoof_blocked = await uc.post(
            endpoint,
            headers={**base_headers, "X-Forwarded-For": "2001:db8:f00d:cafe::1"},
        )
        assert spoof_blocked.status_code == 429

    buckets = app.state.playback_rate_limiter._buckets
    assert "203.0.113.10" in buckets
    assert "::ffff:203.0.113.10" not in buckets
    assert "203.0.113.11" in buckets
    assert "::1" in buckets
    assert "::/64" not in buckets
    assert "198.51.100.55" in buckets
