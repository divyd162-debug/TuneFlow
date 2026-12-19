"""PostgreSQL-backed API tests for /api/v1 playlist CRUD, visibility, membership, and reorder."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.database import get_db_session
from app.core.errors import AppError
from app.main import create_app
from app.models.playlist import Playlist, PlaylistTrack
from app.modules.catalog.repository import CatalogRepository
from app.modules.catalog.schemas import PaginatedResponse
from app.modules.playlists.repository import PlaylistsRepository
from app.modules.playlists.router import get_playlists_service
from app.modules.playlists.schemas import (
    PlaylistDetail,
    PlaylistSummary,
    PlaylistTrackItem,
)
from app.modules.playlists.service import MAX_SAFE_PLAYLIST_POSITION, PlaylistsService
from scripts.seed import _id, seed_catalog

_EXPECTED_SUMMARY_KEYS = {
    "id",
    "owner_id",
    "owner_display_name",
    "name",
    "description",
    "visibility",
    "is_owner",
    "track_count",
    "created_at",
    "updated_at",
}
_EXPECTED_DETAIL_KEYS = _EXPECTED_SUMMARY_KEYS | {"tracks"}
_EXPECTED_TRACK_ITEM_KEYS = {"track", "position", "added_at"}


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


def _build_client(db_engine: AsyncEngine) -> httpx.AsyncClient:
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
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=local_app),
        base_url="http://testserver",
    )


def _assert_no_store_headers(response: httpx.Response) -> None:
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["pragma"] == "no-cache"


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


async def _get_playlist_positions(
    db_session: AsyncSession,
    playlist_id: uuid.UUID,
) -> list[tuple[uuid.UUID, int]]:
    rows = (
        await db_session.execute(
            select(PlaylistTrack.track_id, PlaylistTrack.position)
            .where(PlaylistTrack.playlist_id == playlist_id)
            .order_by(PlaylistTrack.position.asc())
        )
    ).all()
    return [(track_id, int(pos)) for track_id, pos in rows]


async def _get_playlist_fresh(db_session: AsyncSession, playlist_id: uuid.UUID) -> Playlist:
    row = await db_session.scalar(
        select(Playlist).where(Playlist.id == playlist_id).execution_options(populate_existing=True)
    )
    assert row is not None
    return row


# ---------------------------------------------------------------------------
# A. Authentication, CSRF, Origin, and dependency order
# ---------------------------------------------------------------------------


async def test_playlists_auth_origin_csrf_dependency_order_and_autobegin(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    track_id = _id("track:1")

    # Seed a private playlist so security failures prove non-disclosure before auth/CSRF.
    async with _build_client(db_engine) as owner_client:
        await _register_user(
            owner_client,
            email="pl-sec-owner@example.com",
            display_name="Sec Owner",
        )
        created = await owner_client.post(
            "/api/v1/playlists",
            headers=await _csrf_headers(owner_client),
            json={"name": "Private Target", "visibility": "private"},
        )
        assert created.status_code == 201
        private_id = uuid.UUID(created.json()["id"])

    # Anonymous GET /me/playlists -> 401 unauthenticated.
    anon_list = await db_client.get("/api/v1/me/playlists")
    _assert_error_envelope(anon_list, status_code=401, code="unauthenticated")

    unsafe_calls: list[tuple[str, str, dict[str, object] | None]] = [
        ("POST", "/api/v1/playlists", {"name": "Blocked"}),
        ("PATCH", f"/api/v1/playlists/{private_id}", {"name": "Hijack"}),
        ("DELETE", f"/api/v1/playlists/{private_id}", None),
        ("POST", f"/api/v1/playlists/{private_id}/tracks", {"track_id": str(track_id)}),
        ("PUT", f"/api/v1/playlists/{private_id}/tracks/order", {"track_ids": []}),
        ("DELETE", f"/api/v1/playlists/{private_id}/tracks/{track_id}", None),
    ]

    preauth_headers = await _csrf_headers(db_client)
    for method, path, payload in unsafe_calls:
        # Missing Origin/Referer passes Origin check and fails closed at CSRF -> 403 csrf_invalid.
        no_origin = await db_client.request(method, path, json=payload)
        _assert_error_envelope(no_origin, status_code=403, code="csrf_invalid")

        # Untrusted Origin (even with valid pre-auth CSRF) -> 403 origin_not_allowed.
        bad_origin = await db_client.request(
            method,
            path,
            headers=_with_origin(preauth_headers),
            json=payload,
        )
        _assert_error_envelope(bad_origin, status_code=403, code="origin_not_allowed")

        # Valid Origin, missing CSRF -> 403 csrf_invalid.
        missing_csrf = await db_client.request(
            method,
            path,
            headers={"Origin": "http://localhost:5173"},
            json=payload,
        )
        _assert_error_envelope(missing_csrf, status_code=403, code="csrf_invalid")

        # Valid Origin, invalid CSRF -> 403 csrf_invalid.
        bad_csrf = await db_client.request(
            method,
            path,
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "invalid-token"},
            json=payload,
        )
        _assert_error_envelope(bad_csrf, status_code=403, code="csrf_invalid")

        # Valid Origin + valid pre-auth CSRF, no session -> 401 unauthenticated (never 404).
        unauth = await db_client.request(method, path, headers=preauth_headers, json=payload)
        _assert_error_envelope(unauth, status_code=401, code="unauthenticated")

    # Authenticated user with bad Origin/CSRF also fails 403 without mutating state.
    await _register_user(db_client, email="pl-sec-actor@example.com", display_name="Sec Actor")
    authed_csrf = await _csrf_headers(db_client)
    bad_origin_create = await db_client.post(
        "/api/v1/playlists",
        headers=_with_origin(authed_csrf),
        json={"name": "Should Not Exist"},
    )
    _assert_error_envelope(bad_origin_create, status_code=403, code="origin_not_allowed")
    bad_csrf_create = await db_client.post(
        "/api/v1/playlists",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "forged"},
        json={"name": "Should Not Exist"},
    )
    _assert_error_envelope(bad_csrf_create, status_code=403, code="csrf_invalid")

    # Immediate subsequent authenticated writes run on an autobegun session (last_seen_at < 300s).
    ok_create = await db_client.post(
        "/api/v1/playlists",
        headers=authed_csrf,
        json={"name": "Autobegin Mix"},
    )
    assert ok_create.status_code == 201
    created_id = uuid.UUID(ok_create.json()["id"])
    ok_add = await db_client.post(
        f"/api/v1/playlists/{created_id}/tracks",
        headers=authed_csrf,
        json={"track_id": str(track_id)},
    )
    assert ok_add.status_code == 201
    ok_reorder = await db_client.put(
        f"/api/v1/playlists/{created_id}/tracks/order",
        headers=authed_csrf,
        json={"track_ids": [str(track_id)]},
    )
    assert ok_reorder.status_code == 200


# ---------------------------------------------------------------------------
# B. Create & list owned playlists
# ---------------------------------------------------------------------------


async def test_create_and_list_playlists_contracts_pagination_ordering_and_quota(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner_a_id = await _register_user(
        db_client,
        email="pl-owner-a@example.com",
        display_name="Owner A",
    )
    csrf = await _csrf_headers(db_client)

    # Extra body fields (including forged owner_id) fail 422.
    forged_body = await db_client.post(
        "/api/v1/playlists",
        headers=csrf,
        json={"name": "Spoofed", "owner_id": str(uuid.uuid4())},
    )
    _assert_error_envelope(forged_body, status_code=422, code="validation_error")

    blank_name = await db_client.post(
        "/api/v1/playlists",
        headers=csrf,
        json={"name": "   "},
    )
    _assert_error_envelope(blank_name, status_code=422, code="validation_error")

    # Query params ?user_id= / ?owner_id= are ignored; owner comes from session.
    other_id = uuid.uuid4()
    created_1 = await db_client.post(
        f"/api/v1/playlists?user_id={other_id}&owner_id={other_id}",
        headers=csrf,
        json={"name": "  Night Drive  ", "description": "  Late synth  "},
    )
    assert created_1.status_code == 201
    c1_json = created_1.json()
    assert set(c1_json.keys()) == _EXPECTED_DETAIL_KEYS
    c1 = PlaylistDetail.model_validate(c1_json)
    assert c1.owner_id == owner_a_id
    assert c1.owner_display_name == "Owner A"
    assert c1.name == "Night Drive"
    assert c1.description == "Late synth"
    assert c1.visibility == "private"
    assert c1.is_owner is True
    assert c1.track_count == 0
    assert c1.tracks == []

    # Duplicate playlist names owned by the same user are permitted.
    created_2 = await db_client.post(
        "/api/v1/playlists",
        headers=csrf,
        json={"name": "Night Drive", "visibility": "public"},
    )
    assert created_2.status_code == 201
    c2 = PlaylistDetail.model_validate(created_2.json())
    assert c2.id != c1.id
    assert c2.name == "Night Drive"
    assert c2.visibility == "public"
    assert c2.description is None

    # Create a third playlist for tie-break ordering and published-only track_count.
    newer_ts = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)
    tie_ts = newer_ts - timedelta(hours=1)
    id_tie_low = uuid.UUID("00000000-0000-4000-8000-000000000010")
    id_tie_high = uuid.UUID("00000000-0000-4000-8000-000000000020")

    pl_low = await _get_playlist_fresh(db_session, c1.id)
    pl_high = await _get_playlist_fresh(db_session, c2.id)
    pl_low.updated_at = tie_ts
    pl_high.updated_at = tie_ts
    # Replace IDs deterministically via fresh seeded rows while keeping API-created rows isolated.
    db_session.add_all(
        [
            Playlist(
                id=id_tie_low,
                owner_id=owner_a_id,
                name="Tie Low",
                visibility="private",
                created_at=tie_ts,
                updated_at=tie_ts,
            ),
            Playlist(
                id=id_tie_high,
                owner_id=owner_a_id,
                name="Tie High",
                visibility="private",
                created_at=tie_ts,
                updated_at=tie_ts,
            ),
            Playlist(
                owner_id=owner_a_id,
                name="Newest Mixed",
                visibility="public",
                created_at=newer_ts,
                updated_at=newer_ts,
            ),
        ]
    )
    await db_session.flush()
    newest_row = await db_session.scalar(
        select(Playlist).where(Playlist.owner_id == owner_a_id, Playlist.name == "Newest Mixed")
    )
    assert newest_row is not None
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=newest_row.id, track_id=_id("track:1"), position=0),
            PlaylistTrack(playlist_id=newest_row.id, track_id=_id("track:2"), position=1),
            PlaylistTrack(playlist_id=newest_row.id, track_id=_id("track:10-draft"), position=2),
            PlaylistTrack(playlist_id=newest_row.id, track_id=_id("track:9-archived"), position=3),
            PlaylistTrack(playlist_id=id_tie_low, track_id=_id("track:9-archived"), position=0),
        ]
    )
    await db_session.commit()

    # Default listing returns exact schema, cache headers, ordering, and published-only count.
    list_resp = await db_client.get("/api/v1/me/playlists")
    assert list_resp.status_code == 200
    _assert_no_store_headers(list_resp)
    list_json = list_resp.json()
    assert set(list_json.keys()) == {"items", "page", "page_size", "total"}
    parsed = PaginatedResponse[PlaylistSummary].model_validate(list_json)
    assert parsed.page == 1
    assert parsed.page_size == 20
    assert parsed.total == 5
    for item_json in list_json["items"]:
        assert set(item_json.keys()) == _EXPECTED_SUMMARY_KEYS

    expected_tie_order = sorted([c1.id, c2.id, id_tie_low, id_tie_high])
    assert [item.id for item in parsed.items] == [newest_row.id, *expected_tie_order]
    assert parsed.items[0].track_count == 2  # excludes draft and archived
    assert next(i for i in parsed.items if i.id == id_tie_low).track_count == 0

    # Pagination bounds and out-of-range page.
    page_resp = await db_client.get("/api/v1/me/playlists?page=2&page_size=2")
    assert page_resp.status_code == 200
    _assert_no_store_headers(page_resp)
    page_data = PaginatedResponse[PlaylistSummary].model_validate(page_resp.json())
    assert page_data.page == 2
    assert page_data.page_size == 2
    assert page_data.total == 5
    assert [item.id for item in page_data.items] == expected_tie_order[1:3]

    page_99 = await db_client.get("/api/v1/me/playlists?page=99&page_size=2")
    assert page_99.status_code == 200
    assert page_99.json()["items"] == []
    assert page_99.json()["total"] == 5

    for bad_query in ("page=0", "page_size=0", "page_size=51"):
        bad_page = await db_client.get(f"/api/v1/me/playlists?{bad_query}")
        _assert_error_envelope(bad_page, status_code=422, code="validation_error")

    # Owner isolation: User B cannot see User A's playlists even with ?user_id=<owner_a_id>.
    async with _build_client(db_engine) as client_b:
        await _register_user(client_b, email="pl-owner-b@example.com", display_name="Owner B")
        b_list = await client_b.get(f"/api/v1/me/playlists?user_id={owner_a_id}")
        assert b_list.status_code == 200
        _assert_no_store_headers(b_list)
        assert b_list.json() == {"items": [], "page": 1, "page_size": 20, "total": 0}

    # Default quota enforcement (MAX_PLAYLISTS_PER_USER = 100) -> 409 playlist_limit_exceeded.
    current_count = int(
        (
            await db_session.scalar(
                select(func.count(Playlist.id)).where(Playlist.owner_id == owner_a_id)
            )
        )
        or 0
    )
    db_session.add_all(
        [
            Playlist(owner_id=owner_a_id, name=f"Fill {i}", visibility="private")
            for i in range(100 - current_count)
        ]
    )
    await db_session.commit()

    quota_err = await db_client.post(
        "/api/v1/playlists",
        headers=csrf,
        json={"name": "Playlist 101"},
    )
    _assert_error_envelope(quota_err, status_code=409, code="playlist_limit_exceeded")


# ---------------------------------------------------------------------------
# C & D. Visibility, authorization, caching headers, and header merging
# ---------------------------------------------------------------------------


async def test_visibility_authorization_transitions_and_detail_cache_headers(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    t1 = _id("track:1")
    await _register_user(db_client, email="pl-vis-owner@example.com", display_name="Vis Owner")
    owner_csrf = await _csrf_headers(db_client)

    priv_resp = await db_client.post(
        "/api/v1/playlists",
        headers=owner_csrf,
        json={"name": "Secret List", "visibility": "private"},
    )
    pub_resp = await db_client.post(
        "/api/v1/playlists",
        headers=owner_csrf,
        json={"name": "Shared List", "visibility": "public"},
    )
    assert priv_resp.status_code == 201
    assert pub_resp.status_code == 201
    priv_id = uuid.UUID(priv_resp.json()["id"])
    pub_id = uuid.UUID(pub_resp.json()["id"])
    missing_id = uuid.uuid4()

    add_pub = await db_client.post(
        f"/api/v1/playlists/{pub_id}/tracks",
        headers=owner_csrf,
        json={"track_id": str(t1)},
    )
    assert add_pub.status_code == 201

    # Owner GETs return 200 with is_owner=True and no-store cache headers.
    for pid in (priv_id, pub_id):
        owner_get = await db_client.get(f"/api/v1/playlists/{pid}")
        assert owner_get.status_code == 200
        _assert_no_store_headers(owner_get)
        assert PlaylistDetail.model_validate(owner_get.json()).is_owner is True

    async with (
        _build_client(db_engine) as anon_client,
        _build_client(db_engine) as visitor_client,
    ):
        await _register_user(
            visitor_client,
            email="pl-vis-visitor@example.com",
            display_name="Vis Visitor",
        )
        visitor_csrf = await _csrf_headers(visitor_client)

        # Missing UUID and private playlist return identical 404 + no-store headers.
        for target_id in (priv_id, missing_id):
            anon_404 = await anon_client.get(f"/api/v1/playlists/{target_id}")
            _assert_error_envelope(
                anon_404,
                status_code=404,
                code="playlist_not_found",
                message="Playlist not found",
            )
            _assert_no_store_headers(anon_404)

            vis_404 = await visitor_client.get(f"/api/v1/playlists/{target_id}")
            _assert_error_envelope(
                vis_404,
                status_code=404,
                code="playlist_not_found",
                message="Playlist not found",
            )
            _assert_no_store_headers(vis_404)

        # Non-owner mutations on private playlist return 404 playlist_not_found.
        priv_mutations = [
            ("PATCH", f"/api/v1/playlists/{priv_id}", {"name": "Nope"}),
            ("DELETE", f"/api/v1/playlists/{priv_id}", None),
            ("POST", f"/api/v1/playlists/{priv_id}/tracks", {"track_id": str(t1)}),
            ("DELETE", f"/api/v1/playlists/{priv_id}/tracks/{t1}", None),
            ("PUT", f"/api/v1/playlists/{priv_id}/tracks/order", {"track_ids": []}),
        ]
        for method, path, payload in priv_mutations:
            resp = await visitor_client.request(method, path, headers=visitor_csrf, json=payload)
            _assert_error_envelope(
                resp,
                status_code=404,
                code="playlist_not_found",
                message="Playlist not found",
            )

        # Public playlist is readable by anonymous & visitor with is_owner=False + no-store.
        for client in (anon_client, visitor_client):
            pub_get = await client.get(f"/api/v1/playlists/{pub_id}")
            assert pub_get.status_code == 200
            _assert_no_store_headers(pub_get)
            detail = PlaylistDetail.model_validate(pub_get.json())
            assert detail.is_owner is False
            assert [item.track.id for item in detail.tracks] == [t1]

        # Non-owner mutations on public playlist return 403 playlist_forbidden.
        pub_mutations = [
            ("PATCH", f"/api/v1/playlists/{pub_id}", {"name": "Nope"}),
            ("DELETE", f"/api/v1/playlists/{pub_id}", None),
            ("POST", f"/api/v1/playlists/{pub_id}/tracks", {"track_id": str(t1)}),
            ("DELETE", f"/api/v1/playlists/{pub_id}/tracks/{t1}", None),
            ("PUT", f"/api/v1/playlists/{pub_id}/tracks/order", {"track_ids": [str(t1)]}),
        ]
        for method, path, payload in pub_mutations:
            resp = await visitor_client.request(method, path, headers=visitor_csrf, json=payload)
            _assert_error_envelope(resp, status_code=403, code="playlist_forbidden")

        # Visibility transition: private -> public -> private takes effect immediately.
        make_public = await db_client.patch(
            f"/api/v1/playlists/{priv_id}",
            headers=owner_csrf,
            json={"visibility": "public"},
        )
        assert make_public.status_code == 200
        assert make_public.json()["visibility"] == "public"

        now_visible = await anon_client.get(f"/api/v1/playlists/{priv_id}")
        assert now_visible.status_code == 200
        _assert_no_store_headers(now_visible)
        assert now_visible.json()["is_owner"] is False

        make_private = await db_client.patch(
            f"/api/v1/playlists/{priv_id}",
            headers=owner_csrf,
            json={"visibility": "private"},
        )
        assert make_private.status_code == 200
        assert make_private.json()["visibility"] == "private"

        hidden_again = await visitor_client.get(f"/api/v1/playlists/{priv_id}")
        _assert_error_envelope(hidden_again, status_code=404, code="playlist_not_found")
        _assert_no_store_headers(hidden_again)

    # Owner DELETE cascades memberships, returns empty 204, and subsequent GET is 404 + no-store.
    del_pub = await db_client.delete(f"/api/v1/playlists/{pub_id}", headers=owner_csrf)
    assert del_pub.status_code == 204
    assert del_pub.content == b""

    after_del = await db_client.get(f"/api/v1/playlists/{pub_id}")
    _assert_error_envelope(after_del, status_code=404, code="playlist_not_found")
    _assert_no_store_headers(after_del)
    assert (
        await db_session.scalar(
            select(func.count(PlaylistTrack.track_id)).where(PlaylistTrack.playlist_id == pub_id)
        )
        == 0
    )


async def test_get_playlist_merges_no_store_headers_without_dropping_existing_app_error_headers(
    db_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    local_app = create_app()

    class _HeaderedErrorService(PlaylistsService):
        async def get_playlist(
            self,
            *,
            playlist_id: uuid.UUID,
            viewer_id: uuid.UUID | None,
        ) -> PlaylistDetail:
            del playlist_id, viewer_id
            raise AppError(
                404,
                "playlist_not_found",
                "Playlist not found",
                headers={"X-Preserve": "yes"},
            )

    async def _override_service() -> AsyncIterator[PlaylistsService]:
        async with session_factory() as session:
            yield _HeaderedErrorService(
                db_session=session,
                playlists_repo=PlaylistsRepository(session),
                catalog_repo=CatalogRepository(session),
                settings=Settings(app_env="test"),
            )

    local_app.dependency_overrides[get_playlists_service] = _override_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=local_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get(f"/api/v1/playlists/{uuid.uuid4()}")
    _assert_error_envelope(resp, status_code=404, code="playlist_not_found")
    _assert_no_store_headers(resp)
    assert resp.headers["x-preserve"] == "yes"


# ---------------------------------------------------------------------------
# E. PATCH validation & partial update behavior
# ---------------------------------------------------------------------------


async def test_patch_playlist_validation_and_normalization(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    await _register_user(db_client, email="pl-patch@example.com", display_name="Patch Owner")
    csrf = await _csrf_headers(db_client)

    created = await db_client.post(
        "/api/v1/playlists",
        headers=csrf,
        json={"name": "Original", "description": "Initial notes", "visibility": "private"},
    )
    assert created.status_code == 201
    playlist_id = uuid.UUID(created.json()["id"])

    invalid_payloads = [
        {},
        {"name": None},
        {"visibility": None},
        {"visibility": "unlisted"},
        {"extra_field": "nope"},
        {"description": "a" * 1001},
    ]
    for bad in invalid_payloads:
        err = await db_client.patch(
            f"/api/v1/playlists/{playlist_id}",
            headers=csrf,
            json=bad,
        )
        _assert_error_envelope(err, status_code=422, code="validation_error")

    # Padded description > 1000 raw chars whose stripped value is 1000 chars is accepted.
    padded_ok = await db_client.patch(
        f"/api/v1/playlists/{playlist_id}",
        headers=csrf,
        json={"description": "  " + ("a" * 1000) + "  "},
    )
    assert padded_ok.status_code == 200
    d1 = PlaylistDetail.model_validate(padded_ok.json())
    assert d1.name == "Original"
    assert d1.visibility == "private"
    assert d1.description == "a" * 1000

    # Empty, whitespace-only, and null descriptions normalize to None; omitted fields persist.
    for clearing_value in ("", "   ", None):
        cleared = await db_client.patch(
            f"/api/v1/playlists/{playlist_id}",
            headers=csrf,
            json={"description": clearing_value},
        )
        assert cleared.status_code == 200
        dc = PlaylistDetail.model_validate(cleared.json())
        assert dc.name == "Original"
        assert dc.visibility == "private"
        assert dc.description is None


# ---------------------------------------------------------------------------
# F. Track membership endpoints
# ---------------------------------------------------------------------------


async def test_playlist_track_membership_endpoints(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    t1 = _id("track:1")
    t2 = _id("track:2")
    t_draft = _id("track:10-draft")
    t_archived = _id("track:9-archived")
    missing_track = uuid.uuid4()

    await _register_user(db_client, email="pl-mem-owner@example.com", display_name="Mem Owner")
    owner_csrf = await _csrf_headers(db_client)

    pub_created = await db_client.post(
        "/api/v1/playlists",
        headers=owner_csrf,
        json={"name": "Membership List", "visibility": "public"},
    )
    priv_created = await db_client.post(
        "/api/v1/playlists",
        headers=owner_csrf,
        json={"name": "Private Mem List", "visibility": "private"},
    )
    pub_id = uuid.UUID(pub_created.json()["id"])
    priv_id = uuid.UUID(priv_created.json()["id"])

    # Public non-owner receives 403 before track lookup (draft, archived, nonexistent).
    async with _build_client(db_engine) as visitor_client:
        await _register_user(
            visitor_client,
            email="pl-mem-visitor@example.com",
            display_name="Mem Visitor",
        )
        visitor_csrf = await _csrf_headers(visitor_client)
        for probe_track in (t_draft, t_archived, missing_track):
            pub_forbidden = await visitor_client.post(
                f"/api/v1/playlists/{pub_id}/tracks",
                headers=visitor_csrf,
                json={"track_id": str(probe_track)},
            )
            _assert_error_envelope(pub_forbidden, status_code=403, code="playlist_forbidden")
        priv_not_found = await visitor_client.post(
            f"/api/v1/playlists/{priv_id}/tracks",
            headers=visitor_csrf,
            json={"track_id": str(missing_track)},
        )
        _assert_error_envelope(priv_not_found, status_code=404, code="playlist_not_found")

    # Owner cannot add draft, archived, or nonexistent tracks.
    for ineligible in (t_draft, t_archived, missing_track):
        bad_track = await db_client.post(
            f"/api/v1/playlists/{pub_id}/tracks",
            headers=owner_csrf,
            json={"track_id": str(ineligible)},
        )
        _assert_error_envelope(bad_track, status_code=404, code="track_not_found")

    # Backdate updated_at to verify add bumps it and no-op delete preserves it.
    earlier = datetime(2025, 2, 1, 0, 0, 0, tzinfo=UTC)
    pl_row = await _get_playlist_fresh(db_session, pub_id)
    pl_row.updated_at = earlier
    await db_session.commit()

    added = await db_client.post(
        f"/api/v1/playlists/{pub_id}/tracks",
        headers=owner_csrf,
        json={"track_id": str(t1)},
    )
    assert added.status_code == 201
    added_json = added.json()
    assert set(added_json.keys()) == _EXPECTED_TRACK_ITEM_KEYS
    item = PlaylistTrackItem.model_validate(added_json)
    assert item.track.id == t1
    assert item.position == 0
    assert item.added_at is not None
    assert (await _get_playlist_fresh(db_session, pub_id)).updated_at > earlier

    # Duplicate track -> 409 playlist_track_exists.
    dup = await db_client.post(
        f"/api/v1/playlists/{pub_id}/tracks",
        headers=owner_csrf,
        json={"track_id": str(t1)},
    )
    _assert_error_envelope(dup, status_code=409, code="playlist_track_exists")

    # Seed hidden draft & archived rows directly; physical cap of 3 must reject adding t2.
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=pub_id, track_id=t_draft, position=2),
            PlaylistTrack(playlist_id=pub_id, track_id=t_archived, position=5),
        ]
    )
    await db_session.commit()

    monkeypatch.setattr(
        "app.modules.playlists.router.get_settings",
        lambda: Settings(app_env="test", max_playlist_tracks=3),
    )
    cap_err = await db_client.post(
        f"/api/v1/playlists/{pub_id}/tracks",
        headers=owner_csrf,
        json={"track_id": str(t2)},
    )
    _assert_error_envelope(cap_err, status_code=409, code="playlist_track_limit_exceeded")

    # Owner can remove draft and archived rows (204 empty body); sparse positions persist.
    for hidden_id in (t_draft, t_archived):
        rem_hidden = await db_client.delete(
            f"/api/v1/playlists/{pub_id}/tracks/{hidden_id}",
            headers=owner_csrf,
        )
        assert rem_hidden.status_code == 204
        assert rem_hidden.content == b""

    assert await _get_playlist_positions(db_session, pub_id) == [(t1, 0)]

    # Removing published t1 succeeds; repeated no-op removal returns 204 without bumping updated_at.
    rem_pub = await db_client.delete(f"/api/v1/playlists/{pub_id}/tracks/{t1}", headers=owner_csrf)
    assert rem_pub.status_code == 204
    assert rem_pub.content == b""

    frozen_ts = datetime(2025, 2, 2, 0, 0, 0, tzinfo=UTC)
    pl_frozen = await _get_playlist_fresh(db_session, pub_id)
    pl_frozen.updated_at = frozen_ts
    await db_session.commit()

    noop_del = await db_client.delete(
        f"/api/v1/playlists/{pub_id}/tracks/{t1}",
        headers=owner_csrf,
    )
    assert noop_del.status_code == 204
    assert noop_del.content == b""
    assert (await _get_playlist_fresh(db_session, pub_id)).updated_at == frozen_ts


# ---------------------------------------------------------------------------
# G & H. Reorder endpoint & /tracks/order route-order regression
# ---------------------------------------------------------------------------


async def test_reorder_endpoint_and_route_order_regression(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    t1 = _id("track:1")
    t2 = _id("track:2")
    t3 = _id("track:3")
    t_archived = _id("track:9-archived")
    t_draft = _id("track:10-draft")

    await _register_user(db_client, email="pl-reorder@example.com", display_name="Reorder Owner")
    csrf = await _csrf_headers(db_client)

    empty_resp = await db_client.post(
        "/api/v1/playlists",
        headers=csrf,
        json={"name": "Empty Reorder", "visibility": "private"},
    )
    mixed_resp = await db_client.post(
        "/api/v1/playlists",
        headers=csrf,
        json={"name": "Mixed Reorder", "visibility": "private"},
    )
    empty_id = uuid.UUID(empty_resp.json()["id"])
    mixed_id = uuid.UUID(mixed_resp.json()["id"])

    # Empty playlist reorder returns 200 with tracks=[] and leaves updated_at unchanged.
    frozen_empty = datetime(2025, 2, 3, 0, 0, 0, tzinfo=UTC)
    empty_row = await _get_playlist_fresh(db_session, empty_id)
    empty_row.updated_at = frozen_empty
    await db_session.commit()

    empty_reorder = await db_client.put(
        f"/api/v1/playlists/{empty_id}/tracks/order",
        headers=csrf,
        json={"track_ids": []},
    )
    assert empty_reorder.status_code == 200
    assert set(empty_reorder.json().keys()) == _EXPECTED_DETAIL_KEYS
    empty_detail = PlaylistDetail.model_validate(empty_reorder.json())
    assert empty_detail.tracks == []
    assert empty_detail.track_count == 0
    assert empty_detail.updated_at == frozen_empty

    # Seed interleaved published + hidden rows with sparse positions.
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=mixed_id, track_id=t1, position=0),
            PlaylistTrack(playlist_id=mixed_id, track_id=t_archived, position=3),
            PlaylistTrack(playlist_id=mixed_id, track_id=t2, position=6),
            PlaylistTrack(playlist_id=mixed_id, track_id=t_draft, position=9),
        ]
    )
    await db_session.flush()
    earlier = datetime(2025, 2, 4, 0, 0, 0, tzinfo=UTC)
    mixed_row = await _get_playlist_fresh(db_session, mixed_id)
    mixed_row.updated_at = earlier
    await db_session.commit()

    # Duplicate IDs -> 422 validation_error.
    dup_err = await db_client.put(
        f"/api/v1/playlists/{mixed_id}/tracks/order",
        headers=csrf,
        json={"track_ids": [str(t1), str(t1)]},
    )
    _assert_error_envelope(dup_err, status_code=422, code="validation_error")

    # Missing, extra, unknown, and hidden IDs -> 409 playlist_tracks_mismatch.
    for bad_ids in (
        [t1],
        [t1, t2, t3],
        [t1, t2, uuid.uuid4()],
        [t1, t_archived, t2],
        [t1, t_draft],
    ):
        mismatch = await db_client.put(
            f"/api/v1/playlists/{mixed_id}/tracks/order",
            headers=csrf,
            json={"track_ids": [str(tid) for tid in bad_ids]},
        )
        _assert_error_envelope(
            mismatch,
            status_code=409,
            code="playlist_tracks_mismatch",
            message="Submitted track_ids do not match current playlist tracks",
        )

    # Valid reorder returns dense 0..K-1, hides draft/archived rows, preserves trailing order,
    # and bumps parent updated_at.
    reordered = await db_client.put(
        f"/api/v1/playlists/{mixed_id}/tracks/order",
        headers=csrf,
        json={"track_ids": [str(t2), str(t1)]},
    )
    assert reordered.status_code == 200
    reordered_json = reordered.json()
    assert set(reordered_json.keys()) == _EXPECTED_DETAIL_KEYS
    detail = PlaylistDetail.model_validate(reordered_json)
    assert detail.track_count == 2
    assert [(item.track.id, item.position) for item in detail.tracks] == [(t2, 0), (t1, 1)]
    assert detail.updated_at > earlier
    assert await _get_playlist_positions(db_session, mixed_id) == [
        (t2, 0),
        (t1, 1),
        (t_archived, 2),
        (t_draft, 3),
    ]

    # Overflow beyond MAX_SAFE_PLAYLIST_POSITION -> 409 playlist_position_space_exhausted.
    pt_overflow = await db_session.scalar(
        select(PlaylistTrack).where(
            PlaylistTrack.playlist_id == mixed_id,
            PlaylistTrack.track_id == t1,
        )
    )
    assert pt_overflow is not None
    pt_overflow.position = MAX_SAFE_PLAYLIST_POSITION + 1
    await db_session.commit()

    overflow_err = await db_client.put(
        f"/api/v1/playlists/{mixed_id}/tracks/order",
        headers=csrf,
        json={"track_ids": [str(t1), str(t2)]},
    )
    _assert_error_envelope(
        overflow_err,
        status_code=409,
        code="playlist_position_space_exhausted",
        message="Playlist position range exhausted",
    )

    # Route-order regression: unsupported methods on /tracks/order return 405 (not 422/403).
    del_order = await db_client.delete(
        f"/api/v1/playlists/{mixed_id}/tracks/order",
        headers=csrf,
    )
    _assert_error_envelope(del_order, status_code=405, code="http_405")
    assert del_order.headers["allow"] == "PUT"

    for method in ("GET", "POST", "PATCH"):
        unsupported = await db_client.request(
            method,
            f"/api/v1/playlists/{mixed_id}/tracks/order",
            headers=csrf,
        )
        _assert_error_envelope(unsupported, status_code=405, code="http_405")

    # Non-order invalid track_id still hits DELETE /tracks/{track_id} UUID validation (422).
    bad_track_uuid = await db_client.delete(
        f"/api/v1/playlists/{mixed_id}/tracks/not-a-uuid",
        headers=csrf,
    )
    _assert_error_envelope(bad_track_uuid, status_code=422, code="validation_error")
