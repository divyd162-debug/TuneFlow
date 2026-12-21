"""PostgreSQL-backed API tests for POST /api/v1/playback/events."""

import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import CsrfService
from app.main import create_app
from app.models.catalog import Track
from app.models.playback import PlayEvent
from app.modules.auth.dependencies import (
    get_auth_rate_limiters,
    get_current_user,
    require_csrf,
    require_origin_and_referer,
)
from app.modules.auth.service import AuthService
from app.modules.playback.router import (
    get_playback_events_rate_limiter,
    get_playback_events_service,
    require_playback_events_user_rate_limit,
)
from app.modules.playback.schemas import PlayEventRecordResponse
from app.modules.playback.service import PlaybackService
from scripts.seed import _id, seed_catalog

TEST_SECRET = "0123456789abcdef" * 4


@pytest.fixture()
def playback_events_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    media_root = tmp_path / "media"
    demo_dir = media_root / "demo"
    demo_dir.mkdir(parents=True)
    (demo_dir / "glass-skyline.mp3").write_bytes(b"ID3" + b"\x00" * 2045)

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LOCAL_MEDIA_ROOT", str(media_root))
    monkeypatch.setenv("MEDIA_SIGNING_SECRET", TEST_SECRET)
    monkeypatch.setenv("FRONTEND_ORIGIN", "http://localhost:5173")
    monkeypatch.setenv("PLAYBACK_EVENTS_RATE_LIMIT", "30")
    monkeypatch.setenv("PLAYBACK_EVENTS_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    try:
        yield media_root
    finally:
        get_settings.cache_clear()


async def _csrf_headers(
    client: httpx.AsyncClient,
    *,
    origin: str = "http://localhost:5173",
) -> dict[str, str]:
    csrf_resp = await client.get("/api/v1/auth/csrf")
    assert csrf_resp.status_code == 200
    token = csrf_resp.json()["csrf_token"]
    return {"Origin": origin, "X-CSRF-Token": token}


async def _register_user(
    client: httpx.AsyncClient,
    *,
    email: str,
    display_name: str,
    password: str = "correct-horse-battery-123",
) -> uuid.UUID:
    resp = await client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(client),
        json={
            "email": email,
            "password": password,
            "display_name": display_name,
        },
    )
    assert resp.status_code == 201
    return uuid.UUID(resp.json()["id"])


def _build_client(db_engine: AsyncEngine) -> tuple[FastAPI, httpx.AsyncClient]:
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    local_app = create_app()

    async def _override_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    local_app.dependency_overrides[get_db_session] = _override_session
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=local_app),
        base_url="http://testserver",
    )
    return local_app, client


def _valid_event_payload(
    track_id: uuid.UUID,
    *,
    idempotency_key: str | None = None,
    played_ms: int = 30_000,
    started_at: datetime | None = None,
    source: str | None = "player",
) -> dict[str, object]:
    return {
        "track_id": str(track_id),
        "idempotency_key": idempotency_key or f"api_ev_{uuid.uuid4().hex[:16]}",
        "played_ms": played_ms,
        "started_at": (started_at or (datetime.now(UTC) - timedelta(minutes=1))).isoformat(),
        "source": source,
    }


def _assert_error_envelope(
    response: httpx.Response,
    *,
    status_code: int,
    code: str,
    message: str | None = None,
) -> None:
    assert response.status_code == status_code
    body = response.json()
    assert set(body.keys()) == {"error"}
    err = body["error"]
    assert set(err.keys()) == {"code", "message", "request_id"}
    assert err["code"] == code
    assert err["request_id"]
    if message is not None:
        assert err["message"] == message


async def _count_play_events(db_session: AsyncSession) -> int:
    count = await db_session.scalar(select(func.count(PlayEvent.id)))
    return int(count or 0)


def _iter_api_routes(routes: object, prefix: str = "") -> list[tuple[str, APIRoute]]:
    """Recursively collect (full_path, APIRoute) entries across FastAPI _IncludedRouter nodes."""
    collected: list[tuple[str, APIRoute]] = []
    for route in routes:  # type: ignore[attr-defined]
        if isinstance(route, APIRoute):
            collected.append((prefix + route.path, route))
        elif hasattr(route, "original_router"):
            include_context = getattr(route, "include_context", None)
            nested_prefix = prefix + getattr(include_context, "prefix", "")
            collected.extend(_iter_api_routes(route.original_router.routes, nested_prefix))
    return collected


# ---------------------------------------------------------------------------
# A. Success, response contract, validation, and idempotency
# ---------------------------------------------------------------------------


async def test_playback_events_record_dedup_conflict_below_threshold_and_validation(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_events_env: Path,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    track_1 = _id("track:1")  # duration_ms = 214_000
    track_2 = _id("track:2")
    draft_track = _id("track:10-draft")
    archived_track = _id("track:9-archived")

    user_id = await _register_user(
        db_client,
        email="pe-contract@example.com",
        display_name="Play Contract",
    )
    headers = await _csrf_headers(db_client)
    started = (datetime.now(UTC) - timedelta(minutes=2)).replace(microsecond=123_456)
    key = "api_contract_key_01"

    # Below-threshold event -> 200 OK, recorded=False, no row persisted.
    below_resp = await db_client.post(
        "/api/v1/playback/events",
        headers=headers,
        json=_valid_event_payload(
            track_1,
            idempotency_key="below_api_key_01",
            played_ms=29_999,
            started_at=started,
            source="home",
        ),
    )
    assert below_resp.status_code == 200
    assert below_resp.json() == {
        "recorded": False,
        "reason": "below_threshold",
        "event": None,
    }
    assert await _count_play_events(db_session) == 0

    # Valid qualifying event -> 201 Created, persisted under session user_id.
    first_payload = _valid_event_payload(
        track_1,
        idempotency_key=key,
        played_ms=30_000,
        started_at=started,
        source="playlist",
    )
    created_resp = await db_client.post(
        "/api/v1/playback/events",
        headers=headers,
        json=first_payload,
    )
    assert created_resp.status_code == 201
    created_parsed = PlayEventRecordResponse.model_validate(created_resp.json())
    assert created_parsed.recorded is True
    assert created_parsed.reason == "recorded"
    assert created_parsed.event is not None
    assert created_parsed.event.track_id == track_1
    assert created_parsed.event.idempotency_key == key
    assert created_parsed.event.played_ms == 30_000
    assert created_parsed.event.source == "playlist"
    assert created_parsed.event.started_at.astimezone(UTC) == started

    stored_row = await db_session.scalar(
        select(PlayEvent).where(PlayEvent.id == created_parsed.event.id)
    )
    assert stored_row is not None
    assert stored_row.user_id == user_id

    # Exact retry -> 200 OK deduplicated with identical event payload.
    dedup_resp = await db_client.post(
        "/api/v1/playback/events",
        headers=headers,
        json=first_payload,
    )
    assert dedup_resp.status_code == 200
    dedup_parsed = PlayEventRecordResponse.model_validate(dedup_resp.json())
    assert dedup_parsed.recorded is True
    assert dedup_parsed.reason == "deduplicated"
    assert dedup_parsed.event == created_parsed.event

    # Conflicting payload (different played_ms, including below-threshold) -> 409 conflict.
    for conflicting_ms in (30_001, 5_000):
        conflict_resp = await db_client.post(
            "/api/v1/playback/events",
            headers=headers,
            json=_valid_event_payload(
                track_1,
                idempotency_key=key,
                played_ms=conflicting_ms,
                started_at=started,
                source="playlist",
            ),
        )
        _assert_error_envelope(
            conflict_resp,
            status_code=409,
            code="idempotency_key_conflict",
            message="Idempotency key already used with a different play event payload",
        )

    # Different track_id with same key -> 409 conflict.
    diff_track_resp = await db_client.post(
        "/api/v1/playback/events",
        headers=headers,
        json=_valid_event_payload(
            track_2,
            idempotency_key=key,
            played_ms=30_000,
            started_at=started,
            source="playlist",
        ),
    )
    _assert_error_envelope(diff_track_resp, status_code=409, code="idempotency_key_conflict")

    # Missing, draft, and archived tracks -> 404 track_not_found.
    for bad_track in (uuid.uuid4(), draft_track, archived_track):
        missing_resp = await db_client.post(
            "/api/v1/playback/events",
            headers=headers,
            json=_valid_event_payload(bad_track, played_ms=30_000),
        )
        _assert_error_envelope(
            missing_resp,
            status_code=404,
            code="track_not_found",
            message="Track not found",
        )

    # Duration sanity violation (track_1.duration_ms = 214_000 -> max 428_000) -> 422.
    over_duration_resp = await db_client.post(
        "/api/v1/playback/events",
        headers=headers,
        json=_valid_event_payload(track_1, played_ms=428_001),
    )
    _assert_error_envelope(
        over_duration_resp,
        status_code=422,
        code="validation_error",
        message="played_ms must be between 0 and 428000",
    )

    # Extra forbidden fields (user_id, ended_at) -> 422 validation_error.
    for extra in ({"user_id": str(uuid.uuid4())}, {"ended_at": started.isoformat()}):
        extra_resp = await db_client.post(
            "/api/v1/playback/events",
            headers=headers,
            json={**_valid_event_payload(track_1), **extra},
        )
        _assert_error_envelope(extra_resp, status_code=422, code="validation_error")

    assert await _count_play_events(db_session) == 1


# ---------------------------------------------------------------------------
# B. Authentication, Origin, CSRF, and strict dependency execution ordering
# ---------------------------------------------------------------------------


async def test_playback_events_security_and_explicit_dependency_order(
    app: FastAPI,
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    playback_events_env: Path,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    track_id = _id("track:1")
    payload = _valid_event_payload(track_id, played_ms=30_000)

    # Track actual dependency execution order via spies without bypassing real checks.
    events_log: list[str] = []
    orig_origin = require_origin_and_referer
    orig_csrf_precheck = CsrfService.verify_signature_and_expiry
    orig_resolve_session = AuthService.resolve_session
    orig_record = PlaybackService.record_play_event

    async def _spy_origin(request: Request) -> None:
        events_log.append("origin")
        await orig_origin(request)

    def _spy_csrf_precheck(
        self: CsrfService,
        token: str | None,
        *,
        min_remaining_seconds: int = 0,
    ) -> bool:
        events_log.append("csrf")
        return orig_csrf_precheck(self, token, min_remaining_seconds=min_remaining_seconds)

    async def _spy_resolve_session(
        self: AuthService,
        raw_session_token: str | None,
    ) -> object:
        events_log.append("resolve_session")
        return await orig_resolve_session(self, raw_session_token)

    class _SpyLimiter(SlidingWindowRateLimiter):
        async def check(self, client_key: str) -> object:  # type: ignore[override]
            events_log.append(f"rate_limit:{client_key}")
            return await super().check(client_key)

    real_service_called = False

    async def _spy_record(self: PlaybackService, **kwargs: object) -> PlayEventRecordResponse:
        nonlocal real_service_called
        real_service_called = True
        events_log.append("service")
        return await orig_record(self, **kwargs)  # type: ignore[arg-type]

    app.state.playback_events_rate_limiter = _SpyLimiter(max_requests=30, window_seconds=60)
    app.dependency_overrides[require_origin_and_referer] = _spy_origin
    monkeypatch.setattr(CsrfService, "verify_signature_and_expiry", _spy_csrf_precheck)
    monkeypatch.setattr(AuthService, "resolve_session", _spy_resolve_session)
    monkeypatch.setattr(PlaybackService, "record_play_event", _spy_record)

    preauth_headers = await _csrf_headers(db_client)
    events_log.clear()

    # 1. Invalid Origin (with valid pre-auth CSRF) fails before CSRF, DB auth, rate limit, or DB.
    bad_origin = await db_client.post(
        "/api/v1/playback/events",
        headers={**preauth_headers, "Origin": "https://evil.example"},
        json=payload,
    )
    _assert_error_envelope(bad_origin, status_code=403, code="origin_not_allowed")
    assert events_log == ["origin"]
    assert app.state.playback_events_rate_limiter.active_bucket_count == 0

    # 2. Missing Origin/Referer & missing CSRF -> 403 csrf_invalid before auth/rate limit.
    events_log.clear()
    no_csrf = await db_client.post("/api/v1/playback/events", json=payload)
    _assert_error_envelope(no_csrf, status_code=403, code="csrf_invalid")
    assert events_log == ["origin"]
    assert app.state.playback_events_rate_limiter.active_bucket_count == 0

    # 3. Valid Origin + invalid CSRF -> 403 csrf_invalid before resolve_session/rate limit.
    events_log.clear()
    bad_csrf = await db_client.post(
        "/api/v1/playback/events",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "forged"},
        json=payload,
    )
    _assert_error_envelope(bad_csrf, status_code=403, code="csrf_invalid")
    assert events_log == ["origin"]
    assert app.state.playback_events_rate_limiter.active_bucket_count == 0

    # 4. Valid Origin + valid pre-auth CSRF, no session -> 401 before rate limit.
    # require_csrf runs verify_signature_and_expiry before resolve_session, then verify_token.
    events_log.clear()
    anon = await db_client.post(
        "/api/v1/playback/events",
        headers=preauth_headers,
        json=payload,
    )
    _assert_error_envelope(anon, status_code=401, code="unauthenticated")
    assert events_log == ["origin", "csrf", "resolve_session", "csrf"]
    assert app.state.playback_events_rate_limiter.active_bucket_count == 0

    # 5. Authenticated bad Origin/CSRF cannot hit rate limiter or service.
    user_id = await _register_user(
        db_client,
        email="pe-order@example.com",
        display_name="Order User",
    )
    authed_headers = await _csrf_headers(db_client)
    events_log.clear()

    bad_auth_origin = await db_client.post(
        "/api/v1/playback/events",
        headers={**authed_headers, "Origin": "https://evil.example"},
        json=payload,
    )
    _assert_error_envelope(bad_auth_origin, status_code=403, code="origin_not_allowed")
    assert events_log == ["origin"]
    assert real_service_called is False

    events_log.clear()
    bad_auth_csrf = await db_client.post(
        "/api/v1/playback/events",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "forged"},
        json=payload,
    )
    _assert_error_envelope(bad_auth_csrf, status_code=403, code="csrf_invalid")
    assert events_log == ["origin"]
    assert real_service_called is False
    assert app.state.playback_events_rate_limiter.active_bucket_count == 0

    # 6. Valid authenticated request: origin -> csrf -> resolve_session -> rate_limit -> service.
    events_log.clear()
    ok = await db_client.post(
        "/api/v1/playback/events",
        headers=authed_headers,
        json=payload,
    )
    assert ok.status_code == 201
    assert real_service_called is True
    assert events_log == [
        "origin",
        "csrf",
        "resolve_session",
        "csrf",
        f"rate_limit:playback_events:user:{user_id}",
        "service",
    ]
    assert await _count_play_events(db_session) == 1

    # Verify route dependencies preserve exact documented order in FastAPI metadata.
    post_route = next(
        route
        for full_path, route in _iter_api_routes(app.routes)
        if full_path == "/api/v1/playback/events" and "POST" in route.methods
    )
    dep_calls = [dep.call for dep in post_route.dependant.dependencies]
    assert dep_calls == [
        require_origin_and_referer,
        require_csrf,
        require_playback_events_user_rate_limit,
        get_current_user,
        get_playback_events_service,
    ]


# ---------------------------------------------------------------------------
# C. Per-user rate limiting, window recovery, 503 busy handling, and auth isolation
# ---------------------------------------------------------------------------


async def test_playback_events_per_user_rate_limit_and_window_recovery(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    playback_events_env: Path,
) -> None:
    monkeypatch.setenv("PLAYBACK_EVENTS_RATE_LIMIT", "2")
    monkeypatch.setenv("PLAYBACK_EVENTS_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    await seed_catalog(db_session, verify_media=False)
    track_id = _id("track:1")

    now = 1_000.0
    local_app, client_a = _build_client(db_engine)
    local_app.state.rate_limit_clock = lambda: now

    async with (
        client_a,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=local_app),
            base_url="http://testserver",
        ) as client_b,
    ):
        user_a_id = await _register_user(
            client_a,
            email="pe-rl-a@example.com",
            display_name="RL User A",
        )
        user_b_id = await _register_user(
            client_b,
            email="pe-rl-b@example.com",
            display_name="RL User B",
        )
        headers_a = await _csrf_headers(client_a)
        headers_b = await _csrf_headers(client_b)

        # User A consumes both allowed requests.
        r1 = await client_a.post(
            "/api/v1/playback/events",
            headers=headers_a,
            json=_valid_event_payload(track_id),
        )
        now = 1_010.0
        r2 = await client_a.post(
            "/api/v1/playback/events",
            headers=headers_a,
            json=_valid_event_payload(track_id),
        )
        assert r1.status_code == 201
        assert r2.status_code == 201

        # Third request for User A (even with invalid body!) fails at rate limit with 429.
        now = 1_020.0
        limited_a = await client_a.post(
            "/api/v1/playback/events",
            headers=headers_a,
            json={"invalid": True},
        )
        _assert_error_envelope(
            limited_a,
            status_code=429,
            code="rate_limit_exceeded",
            message="Rate limit exceeded. Please try again later.",
        )
        assert int(limited_a.headers["Retry-After"]) == 40

        # User B's bucket is completely independent.
        ok_b = await client_b.post(
            "/api/v1/playback/events",
            headers=headers_b,
            json=_valid_event_payload(track_id),
        )
        assert ok_b.status_code == 201

        buckets = local_app.state.playback_events_rate_limiter._buckets
        assert f"playback_events:user:{user_a_id}" in buckets
        assert f"playback_events:user:{user_b_id}" in buckets
        assert local_app.state.playback_events_rate_limiter.max_buckets == 1600

        # Advance past 60s window for User A's oldest request -> allowed again.
        now = 1_060.1
        recovered_a = await client_a.post(
            "/api/v1/playback/events",
            headers=headers_a,
            json=_valid_event_payload(track_id),
        )
        assert recovered_a.status_code == 201

    assert await _count_play_events(db_session) == 4


async def test_playback_events_capacity_exhaustion_and_runtime_failure_return_503(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    playback_events_env: Path,
) -> None:
    monkeypatch.setenv("PLAYBACK_EVENTS_RATE_LIMIT", "2")
    monkeypatch.setenv("PLAYBACK_EVENTS_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_MAX_TOTAL_BUCKETS", "60")
    get_settings.cache_clear()
    await seed_catalog(db_session, verify_media=False)
    track_id = _id("track:1")

    local_app, client = _build_client(db_engine)
    now = 2_000.0
    local_app.state.rate_limit_clock = lambda: now

    async with client:
        user_id = await _register_user(
            client,
            email="pe-busy@example.com",
            display_name="Busy User",
        )
        headers = await _csrf_headers(client)

        # At total=60, playback_events budget is max(1, int(60 * 0.08)) = 4 buckets.
        limiter = get_playback_events_rate_limiter(
            type("Req", (), {"app": local_app})()  # type: ignore[arg-type]
        )
        assert limiter.max_buckets == 4
        for idx in range(4):
            decision = await limiter.check(f"playback_events:user:seed-{idx}")
            assert decision.allowed is True

        # Unseen authenticated user hits capacity exhaustion -> 503 playback_service_busy.
        busy_resp = await client.post(
            "/api/v1/playback/events",
            headers=headers,
            json=_valid_event_payload(track_id),
        )
        _assert_error_envelope(
            busy_resp,
            status_code=503,
            code="playback_service_busy",
            message="Playback service is temporarily busy. Please try again later.",
        )
        assert int(busy_resp.headers["Retry-After"]) >= 1
        assert await _count_play_events(db_session) == 0

        # Active bucket preserved while unseen key failed closed.
        assert f"playback_events:user:{user_id}" not in limiter._buckets

        # Runtime exception inside limiter.check also fails closed with 503 playback_service_busy.
        async def _broken_check(client_key: str) -> object:
            del client_key
            raise RuntimeError("simulated limiter outage")

        monkeypatch.setattr(limiter, "check", _broken_check)
        outage_resp = await client.post(
            "/api/v1/playback/events",
            headers=headers,
            json=_valid_event_payload(track_id),
        )
        _assert_error_envelope(
            outage_resp,
            status_code=503,
            code="playback_service_busy",
            message="Playback service is temporarily busy. Please try again later.",
        )
        assert outage_resp.headers["Retry-After"] == "5"
        assert await _count_play_events(db_session) == 0

        # Auth limiter 503 error code remains auth_service_busy (untouched by playback events).
        auth_limiters = get_auth_rate_limiters(
            type("Req", (), {"app": local_app})()  # type: ignore[arg-type]
        )
        monkeypatch.setattr(auth_limiters.csrf_ip, "check", _broken_check)
        auth_busy_resp = await client.get("/api/v1/auth/csrf")
        _assert_error_envelope(auth_busy_resp, status_code=503, code="auth_service_busy")
        assert int(auth_busy_resp.headers["Retry-After"]) >= 1


# ---------------------------------------------------------------------------
# D. Route uniqueness, OpenAPI contract, and playback-url regression
# ---------------------------------------------------------------------------


async def test_playback_events_route_mounted_once_openapi_and_playback_url_unchanged(
    app: FastAPI,
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    playback_events_env: Path,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    matching_routes = [
        route
        for full_path, route in _iter_api_routes(app.routes)
        if full_path == "/api/v1/playback/events" and "POST" in route.methods
    ]
    assert len(matching_routes) == 1

    openapi = app.openapi()
    post_op = openapi["paths"]["/api/v1/playback/events"]["post"]
    assert "201" in post_op["responses"]
    assert "200" in post_op["responses"]
    assert "requestBody" in post_op
    assert "PlayEventCreateRequest" in str(post_op["requestBody"])
    assert "PlayEventRecordResponse" in str(post_op["responses"]["201"])
    assert "PlayEventRecordResponse" in str(post_op["responses"]["200"])

    # Existing POST /tracks/{track_id}/playback-url stays anonymous and CSRF-exempt.
    track_id = _id("track:1")
    url_resp = await db_client.post(
        f"/api/v1/tracks/{track_id}/playback-url",
        headers={"Content-Type": "application/json"},
        content=b"{}",
    )
    assert url_resp.status_code == 200
    body = url_resp.json()
    assert body["track_id"] == str(track_id)
    assert body["content_type"] == "audio/mpeg"
    assert body["duration_ms"] == 214_000
    assert "/api/v1/media/stream?" in body["url"]


# ---------------------------------------------------------------------------
# E. Recently played history API (GET /api/v1/me/recently-played)
# ---------------------------------------------------------------------------


def _assert_no_store_headers(response: httpx.Response) -> None:
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["pragma"] == "no-cache"


async def test_recently_played_api_auth_validation_cache_headers_and_isolation(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    playback_events_env: Path,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    track_1, track_2, track_3, track_4 = (
        _id("track:1"),
        _id("track:2"),
        _id("track:3"),
        _id("track:4"),
    )
    local_app, client_a = _build_client(db_engine)
    async with (
        client_a,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=local_app),
            base_url="http://testserver",
        ) as client_b,
    ):
        # Anonymous request -> 401 unauthenticated.
        anon = await client_a.get("/api/v1/me/recently-played")
        _assert_error_envelope(anon, status_code=401, code="unauthenticated")

        user_a_id = await _register_user(
            client_a,
            email="rp-api-a@example.com",
            display_name="RP API A",
        )
        user_b_id = await _register_user(
            client_b,
            email="rp-api-b@example.com",
            display_name="RP API B",
        )

        # Safe GET works with no Origin or CSRF headers; empty history returns exact envelope.
        empty = await client_a.get("/api/v1/me/recently-played")
        assert empty.status_code == 200
        _assert_no_store_headers(empty)
        assert empty.json() == {"items": [], "page": 1, "page_size": 20, "total": 0}

        # Arbitrary Origin is also ignored on this safe GET (no Origin/CSRF enforcement).
        with_untrusted_origin = await client_a.get(
            "/api/v1/me/recently-played",
            headers={"Origin": "https://evil.example"},
        )
        assert with_untrusted_origin.status_code == 200
        _assert_no_store_headers(with_untrusted_origin)

        # Pagination validation bounds (page >= 1, 1 <= page_size <= 50).
        for query in ("page=0", "page_size=0", "page_size=51"):
            bad = await client_a.get(f"/api/v1/me/recently-played?{query}")
            _assert_error_envelope(bad, status_code=422, code="validation_error")

        # Record qualifying events via POST /api/v1/playback/events.
        headers_a = await _csrf_headers(client_a)
        headers_b = await _csrf_headers(client_b)
        spoofed_newer = datetime.now(UTC) + timedelta(minutes=2)
        older_started = datetime.now(UTC) - timedelta(hours=2)

        async def _post_event(
            client: httpx.AsyncClient,
            headers: dict[str, str],
            track_id: uuid.UUID,
            key: str,
            played_ms: int,
            started_at: datetime,
            source: str | None,
        ) -> uuid.UUID:
            resp = await client.post(
                "/api/v1/playback/events",
                headers=headers,
                json=_valid_event_payload(
                    track_id,
                    idempotency_key=key,
                    played_ms=played_ms,
                    started_at=started_at,
                    source=source,
                ),
            )
            assert resp.status_code == 201
            return uuid.UUID(resp.json()["event"]["id"])

        ev_t1_old = await _post_event(
            client_a, headers_a, track_1, "rp_api_t1_old_01", 90_000, spoofed_newer, "search"
        )
        ev_t1_new = await _post_event(
            client_a, headers_a, track_1, "rp_api_t1_new_01", 31_000, older_started, "playlist"
        )
        ev_t2 = await _post_event(
            client_a, headers_a, track_2, "rp_api_t2_000001", 32_000, older_started, "album"
        )
        ev_t3 = await _post_event(
            client_a, headers_a, track_3, "rp_api_t3_000001", 33_000, spoofed_newer, None
        )
        ev_t4_arch = await _post_event(
            client_a, headers_a, track_4, "rp_api_t4_000001", 34_000, spoofed_newer, "home"
        )
        await _post_event(
            client_b, headers_b, track_1, "rp_api_b_t1_0001", 55_000, spoofed_newer, "liked"
        )

        # Assign deterministic server created_at timestamps (with t2/t3 tie) and archive track_4.
        t_old = datetime(2026, 12, 21, 9, 0, 0, tzinfo=UTC)
        t_tie = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
        t_top = datetime(2026, 12, 21, 11, 0, 0, tzinfo=UTC)
        for ev_id, ts in (
            (ev_t1_old, t_old),
            (ev_t1_new, t_top),
            (ev_t2, t_tie),
            (ev_t3, t_tie),
            (ev_t4_arch, t_top + timedelta(minutes=5)),
        ):
            await db_session.execute(
                update(PlayEvent).where(PlayEvent.id == ev_id).values(created_at=ts)
            )
        await db_session.execute(update(Track).where(Track.id == track_4).values(status="archived"))
        await db_session.commit()

        tie_order = sorted([(ev_t2, track_2, 32_000, "album"), (ev_t3, track_3, 33_000, None)])
        tie_winner_id, tie_winner_track, tie_winner_ms, tie_winner_src = tie_order[1]
        tie_loser_id, tie_loser_track, tie_loser_ms, tie_loser_src = tie_order[0]
        del tie_winner_id, tie_loser_id

        # Page 1 (page_size=2); caller-supplied ?user_id=<user_b_id> is ignored.
        page_1 = await client_a.get(
            f"/api/v1/me/recently-played?page=1&page_size=2&user_id={user_b_id}"
        )
        assert page_1.status_code == 200
        _assert_no_store_headers(page_1)
        body_1 = page_1.json()
        assert body_1["page"] == 1
        assert body_1["page_size"] == 2
        assert body_1["total"] == 3
        assert len(body_1["items"]) == 2
        assert set(body_1["items"][0].keys()) == {"track", "played_at", "played_ms", "source"}
        assert body_1["items"][0]["track"]["id"] == str(track_1)
        assert datetime.fromisoformat(body_1["items"][0]["played_at"]).astimezone(UTC) == t_top
        assert body_1["items"][0]["played_ms"] == 31_000
        assert body_1["items"][0]["source"] == "playlist"
        assert body_1["items"][1]["track"]["id"] == str(tie_winner_track)
        assert body_1["items"][1]["played_ms"] == tie_winner_ms
        assert body_1["items"][1]["source"] == tie_winner_src
        assert datetime.fromisoformat(body_1["items"][1]["played_at"]).astimezone(UTC) == t_tie

        # Page 2 (page_size=2) returns the remaining tie item.
        page_2 = await client_a.get("/api/v1/me/recently-played?page=2&page_size=2")
        assert page_2.status_code == 200
        _assert_no_store_headers(page_2)
        body_2 = page_2.json()
        assert body_2["total"] == 3
        assert len(body_2["items"]) == 1
        assert body_2["items"][0]["track"]["id"] == str(tie_loser_track)
        assert body_2["items"][0]["played_ms"] == tie_loser_ms
        assert body_2["items"][0]["source"] == tie_loser_src

        # Out-of-range page preserves accurate distinct-track total.
        page_99 = await client_a.get("/api/v1/me/recently-played?page=99&page_size=2")
        assert page_99.status_code == 200
        _assert_no_store_headers(page_99)
        assert page_99.json() == {"items": [], "page": 99, "page_size": 2, "total": 3}

        # User B sees only their own event even when passing ?user_id=<user_a_id>.
        resp_b = await client_b.get(f"/api/v1/me/recently-played?user_id={user_a_id}")
        assert resp_b.status_code == 200
        _assert_no_store_headers(resp_b)
        body_b = resp_b.json()
        assert body_b["total"] == 1
        assert body_b["items"][0]["track"]["id"] == str(track_1)
        assert body_b["items"][0]["played_ms"] == 55_000
        assert body_b["items"][0]["source"] == "liked"


def test_recently_played_route_mounted_once_and_openapi(app: FastAPI) -> None:
    matching_get = [
        route
        for full_path, route in _iter_api_routes(app.routes)
        if full_path == "/api/v1/me/recently-played" and "GET" in route.methods
    ]
    assert len(matching_get) == 1

    openapi = app.openapi()
    assert "/api/v1/me/recently-played" in openapi["paths"]
    assert "/api/v1/playback/events" in openapi["paths"]
    assert "/api/v1/tracks/{track_id}/playback-url" in openapi["paths"]

    get_op = openapi["paths"]["/api/v1/me/recently-played"]["get"]
    params = {param["name"]: param["schema"] for param in get_op["parameters"]}
    assert params["page"]["default"] == 1
    assert params["page"]["minimum"] == 1
    assert params["page_size"]["default"] == 20
    assert params["page_size"]["minimum"] == 1
    assert params["page_size"]["maximum"] == 50
    assert get_op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/PaginatedResponse_RecentlyPlayedItem_"
    )
