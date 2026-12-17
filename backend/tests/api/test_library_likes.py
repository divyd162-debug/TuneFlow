import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.database import get_db_session
from app.main import create_app
from app.models.catalog import Track
from app.models.library import LikedTrack
from scripts.seed import _id, seed_catalog


def _with_origin(headers: dict[str, str], origin: str = "https://evil.example") -> dict[str, str]:
    return {**headers, "Origin": origin}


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


async def test_liked_tracks_auth_csrf_origin_and_cache_headers(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    track_id = _id("track:1")

    # Anonymous GETs return 401; Option A does not require no-store headers on 401.
    anon_list = await db_client.get("/api/v1/me/liked-tracks")
    assert anon_list.status_code == 401
    assert anon_list.json()["error"]["code"] == "unauthenticated"

    anon_ids = await db_client.get("/api/v1/me/liked-tracks/ids")
    assert anon_ids.status_code == 401
    assert anon_ids.json()["error"]["code"] == "unauthenticated"

    # Untrusted Origin and missing CSRF fail with 403 before session check.
    preauth_headers = await _csrf_headers(db_client)
    bad_origin_put = await db_client.put(
        f"/api/v1/me/liked-tracks/{track_id}",
        headers=_with_origin(preauth_headers),
    )
    assert bad_origin_put.status_code == 403
    assert bad_origin_put.json()["error"]["code"] == "origin_not_allowed"

    missing_csrf_put = await db_client.put(
        f"/api/v1/me/liked-tracks/{track_id}",
        headers={"Origin": "http://localhost:5173"},
    )
    assert missing_csrf_put.status_code == 403
    assert missing_csrf_put.json()["error"]["code"] == "csrf_invalid"

    # Valid Origin + valid pre-auth CSRF without session fails at get_current_user (401).
    anon_put = await db_client.put(
        f"/api/v1/me/liked-tracks/{track_id}",
        headers=preauth_headers,
    )
    assert anon_put.status_code == 401
    assert anon_put.json()["error"]["code"] == "unauthenticated"

    anon_delete = await db_client.delete(
        f"/api/v1/me/liked-tracks/{track_id}",
        headers=await _csrf_headers(db_client),
    )
    assert anon_delete.status_code == 401
    assert anon_delete.json()["error"]["code"] == "unauthenticated"

    # Authenticate user; missing/invalid CSRF and untrusted Origin still fail with 403.
    user_id = await _register_user(
        db_client,
        email="likes-auth@example.com",
        display_name="Likes Auth",
    )
    authed_csrf = await _csrf_headers(db_client)

    authed_bad_origin = await db_client.put(
        f"/api/v1/me/liked-tracks/{track_id}",
        headers=_with_origin(authed_csrf),
    )
    assert authed_bad_origin.status_code == 403
    assert authed_bad_origin.json()["error"]["code"] == "origin_not_allowed"
    assert (
        await db_session.scalar(
            select(func.count(LikedTrack.track_id)).where(
                LikedTrack.user_id == user_id,
                LikedTrack.track_id == track_id,
            )
        )
        == 0
    )

    authed_bad_csrf = await db_client.delete(
        f"/api/v1/me/liked-tracks/{track_id}",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "invalid-token"},
    )
    assert authed_bad_csrf.status_code == 403
    assert authed_bad_csrf.json()["error"]["code"] == "csrf_invalid"

    # Authenticated 200 GET responses carry exact Option A caching headers.
    list_ok = await db_client.get("/api/v1/me/liked-tracks")
    assert list_ok.status_code == 200
    assert list_ok.headers["cache-control"] == "private, no-store"
    assert list_ok.headers["pragma"] == "no-cache"

    ids_ok = await db_client.get("/api/v1/me/liked-tracks/ids")
    assert ids_ok.status_code == 200
    assert ids_ok.headers["cache-control"] == "private, no-store"
    assert ids_ok.headers["pragma"] == "no-cache"

    # Validation 422 preserves standard ErrorResponse without requiring Option A headers.
    invalid_page = await db_client.get("/api/v1/me/liked-tracks?page=0")
    assert invalid_page.status_code == 422
    invalid_body = invalid_page.json()
    assert invalid_body["error"]["code"] == "validation_error"
    assert invalid_body["error"]["request_id"]

    # Untrusted Origin on DELETE also fails with 403 origin_not_allowed and preserves DB row.
    like_ok = await db_client.put(
        f"/api/v1/me/liked-tracks/{track_id}",
        headers=await _csrf_headers(db_client),
    )
    assert like_ok.status_code == 204
    authed_bad_origin_delete = await db_client.delete(
        f"/api/v1/me/liked-tracks/{track_id}",
        headers=_with_origin(await _csrf_headers(db_client)),
    )
    assert authed_bad_origin_delete.status_code == 403
    assert authed_bad_origin_delete.json()["error"]["code"] == "origin_not_allowed"
    assert (
        await db_session.scalar(
            select(func.count(LikedTrack.track_id)).where(
                LikedTrack.user_id == user_id,
                LikedTrack.track_id == track_id,
            )
        )
        == 1
    )


async def test_like_track_idempotent_concurrent_and_publication_checks(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    user_id = await _register_user(
        db_client,
        email="likes-put@example.com",
        display_name="Likes Put",
    )
    session_cookie = db_client.cookies.get("tuneflow_session")
    assert session_cookie is not None

    published_id = _id("track:1")
    draft_id = _id("track:10-draft")
    archived_id = _id("track:9-archived")
    missing_id = uuid.uuid4()

    # Draft, archived, and nonexistent tracks reject with 404 track_not_found.
    for ineligible_id in (draft_id, archived_id, missing_id):
        resp = await db_client.put(
            f"/api/v1/me/liked-tracks/{ineligible_id}",
            headers=await _csrf_headers(db_client),
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "track_not_found"

    # First and repeated PUTs are idempotent (204) and leave exactly 1 row.
    first_put = await db_client.put(
        f"/api/v1/me/liked-tracks/{published_id}",
        headers=await _csrf_headers(db_client),
    )
    assert first_put.status_code == 204
    assert first_put.content == b""

    repeat_put = await db_client.put(
        f"/api/v1/me/liked-tracks/{published_id}",
        headers=await _csrf_headers(db_client),
    )
    assert repeat_put.status_code == 204

    count_after_repeat = await db_session.scalar(
        select(func.count(LikedTrack.track_id)).where(
            LikedTrack.user_id == user_id,
            LikedTrack.track_id == published_id,
        )
    )
    assert count_after_repeat == 1

    # Concurrent duplicate PUTs using independent apps, sessions, and clients.
    concurrent_track_id = _id("track:2")
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async def _concurrent_like() -> int:
        local_app = create_app()

        async def _override():
            async with session_factory() as s:
                yield s

        local_app.dependency_overrides[get_db_session] = _override
        transport = httpx.ASGITransport(app=local_app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            cookies={"tuneflow_session": session_cookie},
        ) as c:
            headers = await _csrf_headers(c)
            res = await c.put(
                f"/api/v1/me/liked-tracks/{concurrent_track_id}",
                headers=headers,
            )
            return res.status_code

    statuses = await asyncio.gather(_concurrent_like(), _concurrent_like())
    assert statuses == [204, 204]

    count_after_concurrent = await db_session.scalar(
        select(func.count(LikedTrack.track_id)).where(
            LikedTrack.user_id == user_id,
            LikedTrack.track_id == concurrent_track_id,
        )
    )
    assert count_after_concurrent == 1


async def test_unlike_track_idempotent_stale_cleanup_and_user_isolation(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    track_published = _id("track:1")
    track_will_archive = _id("track:3")
    track_other = _id("track:4")

    # User A likes two published tracks.
    user_a_id = await _register_user(db_client, email="user-a@example.com", display_name="User A")
    for tid in (track_published, track_will_archive):
        res = await db_client.put(
            f"/api/v1/me/liked-tracks/{tid}",
            headers=await _csrf_headers(db_client),
        )
        assert res.status_code == 204

    # User B cannot delete User A's like or forge ownership via ?user_id=<user_a_id>.
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    app_b = create_app()

    async def _override_b():
        async with session_factory() as s:
            yield s

    app_b.dependency_overrides[get_db_session] = _override_b
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_b),
        base_url="http://testserver",
    ) as client_b:
        user_b_id = await _register_user(
            client_b,
            email="user-b@example.com",
            display_name="User B",
        )
        del_other = await client_b.delete(
            f"/api/v1/me/liked-tracks/{track_published}?user_id={user_a_id}",
            headers=await _csrf_headers(client_b),
        )
        assert del_other.status_code == 204
        assert del_other.content == b""

        put_override = await client_b.put(
            f"/api/v1/me/liked-tracks/{track_other}?user_id={user_a_id}",
            headers=await _csrf_headers(client_b),
        )
        assert put_override.status_code == 204
        assert put_override.content == b""

    still_liked = await db_session.scalar(
        select(LikedTrack).where(
            LikedTrack.user_id == user_a_id,
            LikedTrack.track_id == track_published,
        )
    )
    assert still_liked is not None

    user_b_like = await db_session.scalar(
        select(LikedTrack).where(
            LikedTrack.user_id == user_b_id,
            LikedTrack.track_id == track_other,
        )
    )
    assert user_b_like is not None

    user_a_unliked = await db_session.scalar(
        select(LikedTrack).where(
            LikedTrack.user_id == user_a_id,
            LikedTrack.track_id == track_other,
        )
    )
    assert user_a_unliked is None

    # User A removes an existing like; repeated DELETE succeeds idempotently with empty body.
    del_first = await db_client.delete(
        f"/api/v1/me/liked-tracks/{track_published}",
        headers=await _csrf_headers(db_client),
    )
    assert del_first.status_code == 204
    assert del_first.content == b""
    del_repeat = await db_client.delete(
        f"/api/v1/me/liked-tracks/{track_published}",
        headers=await _csrf_headers(db_client),
    )
    assert del_repeat.status_code == 204
    assert del_repeat.content == b""

    deleted_row = await db_session.scalar(
        select(LikedTrack).where(
            LikedTrack.user_id == user_a_id,
            LikedTrack.track_id == track_published,
        )
    )
    assert deleted_row is None

    # Archive the second liked track; User A can still remove the stale like.
    await db_session.execute(
        update(Track).where(Track.id == track_will_archive).values(status="archived")
    )
    await db_session.commit()

    stale_del = await db_client.delete(
        f"/api/v1/me/liked-tracks/{track_will_archive}",
        headers=await _csrf_headers(db_client),
    )
    assert stale_del.status_code == 204
    assert stale_del.content == b""

    stale_row = await db_session.scalar(
        select(LikedTrack).where(
            LikedTrack.user_id == user_a_id,
            LikedTrack.track_id == track_will_archive,
        )
    )
    assert stale_row is None


async def test_list_liked_tracks_and_ids_pagination_ordering_filtering_and_isolation(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    # User A creates an isolated session first.
    user_a_id = await _register_user(
        db_client,
        email="owner-a@example.com",
        display_name="Owner A",
    )

    # Empty library initially.
    empty_list = await db_client.get("/api/v1/me/liked-tracks")
    assert empty_list.status_code == 200
    assert empty_list.json() == {"items": [], "page": 1, "page_size": 20, "total": 0}
    empty_ids = await db_client.get("/api/v1/me/liked-tracks/ids")
    assert empty_ids.status_code == 200
    assert empty_ids.json() == {"track_ids": []}

    # Seed likes directly with deterministic timestamps (tie-break, newer, archived, draft).
    t1 = _id("track:1")
    t2 = _id("track:2")  # featured track with 2 artists + album + genres
    t3 = _id("track:3")
    t4 = _id("track:4")
    t5 = _id("track:5")

    newer_ts = datetime(2026, 1, 2, 12, 0, 0, tzinfo=UTC)
    tie_ts = newer_ts - timedelta(hours=1)
    tie_low, tie_high = sorted([t1, t3])

    db_session.add_all(
        [
            LikedTrack(user_id=user_a_id, track_id=t2, created_at=newer_ts),
            LikedTrack(user_id=user_a_id, track_id=tie_high, created_at=tie_ts),
            LikedTrack(user_id=user_a_id, track_id=tie_low, created_at=tie_ts),
            LikedTrack(user_id=user_a_id, track_id=t4, created_at=newer_ts + timedelta(hours=1)),
            LikedTrack(user_id=user_a_id, track_id=t5, created_at=newer_ts + timedelta(hours=2)),
        ]
    )
    await db_session.commit()

    # Transition t4 -> archived and t5 -> draft; both must be excluded from list & total.
    await db_session.execute(update(Track).where(Track.id == t4).values(status="archived"))
    await db_session.execute(update(Track).where(Track.id == t5).values(status="draft"))
    await db_session.commit()

    # Verify default pagination and exact order: created_at DESC, track_id ASC.
    default_resp = await db_client.get("/api/v1/me/liked-tracks")
    assert default_resp.status_code == 200
    assert default_resp.headers["cache-control"] == "private, no-store"
    assert default_resp.headers["pragma"] == "no-cache"
    default_body = default_resp.json()
    assert default_body["page"] == 1
    assert default_body["page_size"] == 20
    assert default_body["total"] == 3
    assert [uuid.UUID(item["track"]["id"]) for item in default_body["items"]] == [
        t2,
        tie_low,
        tie_high,
    ]

    # Verify TrackSummary nested serialization succeeded without lazy-loading errors.
    featured_item = default_body["items"][0]
    assert featured_item["liked_at"] is not None
    assert featured_item["track"]["album"]["id"] is not None
    assert featured_item["track"]["album"]["title"]
    assert len(featured_item["track"]["artists"]) == 2
    assert len(featured_item["track"]["genres"]) >= 1

    # Explicit pagination.
    page1 = await db_client.get("/api/v1/me/liked-tracks?page=1&page_size=2")
    assert page1.status_code == 200
    p1 = page1.json()
    assert p1["page"] == 1
    assert p1["page_size"] == 2
    assert p1["total"] == 3
    assert [uuid.UUID(item["track"]["id"]) for item in p1["items"]] == [t2, tie_low]

    page2 = await db_client.get("/api/v1/me/liked-tracks?page=2&page_size=2")
    assert page2.status_code == 200
    p2 = page2.json()
    assert p2["page"] == 2
    assert p2["page_size"] == 2
    assert p2["total"] == 3
    assert [uuid.UUID(item["track"]["id"]) for item in p2["items"]] == [tie_high]

    # Out-of-range page matches existing catalog/search pagination convention.
    page99 = await db_client.get("/api/v1/me/liked-tracks?page=99&page_size=2")
    assert page99.status_code == 200
    p99 = page99.json()
    assert p99["items"] == []
    assert p99["page"] == 99
    assert p99["page_size"] == 2
    assert p99["total"] == 3

    # Validation bounds match catalog/search pagination.
    for invalid_query in ("page=0", "page_size=0", "page_size=51"):
        err = await db_client.get(f"/api/v1/me/liked-tracks?{invalid_query}")
        assert err.status_code == 422, invalid_query
        assert err.json()["error"]["code"] == "validation_error"

    # IDs endpoint returns published liked UUIDs sorted by track_id ASC.
    ids_resp = await db_client.get("/api/v1/me/liked-tracks/ids")
    assert ids_resp.status_code == 200
    assert ids_resp.headers["cache-control"] == "private, no-store"
    assert ids_resp.headers["pragma"] == "no-cache"
    expected_ids = sorted([t2, tie_low, tie_high])
    assert [uuid.UUID(raw) for raw in ids_resp.json()["track_ids"]] == expected_ids

    # User B isolation: cannot view User A's likes even if ?user_id=<user_a_id> is supplied.
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    app_b = create_app()

    async def _override_b():
        async with session_factory() as s:
            yield s

    app_b.dependency_overrides[get_db_session] = _override_b
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_b),
        base_url="http://testserver",
    ) as client_b:
        await _register_user(client_b, email="viewer-b@example.com", display_name="Viewer B")

        b_list = await client_b.get(f"/api/v1/me/liked-tracks?user_id={user_a_id}")
        assert b_list.status_code == 200
        assert b_list.json() == {"items": [], "page": 1, "page_size": 20, "total": 0}

        b_ids = await client_b.get(f"/api/v1/me/liked-tracks/ids?user_id={user_a_id}")
        assert b_ids.status_code == 200
        assert b_ids.json() == {"track_ids": []}
