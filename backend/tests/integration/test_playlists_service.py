import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import Argon2PasswordService, generate_session_token, hash_session_token
from app.models.catalog import Track
from app.models.playlist import Playlist, PlaylistTrack
from app.models.session import Session
from app.models.user import User
from app.modules.auth.repository import AuthRepository
from app.modules.auth.service import AuthService
from app.modules.catalog.repository import CatalogRepository
from app.modules.playlists.repository import PlaylistsRepository
from app.modules.playlists.schemas import (
    PlaylistCreateRequest,
    PlaylistReorderRequest,
    PlaylistUpdateRequest,
)
from app.modules.playlists.service import (
    MAX_SAFE_PLAYLIST_POSITION,
    PG_INT4_MAX,
    PlaylistsService,
)
from scripts.seed import _id, seed_catalog


def _build_service(
    db_session: AsyncSession,
    *,
    playlists_repo: PlaylistsRepository | None = None,
    catalog_repo: CatalogRepository | None = None,
    settings: Settings | None = None,
) -> PlaylistsService:
    effective_settings = settings or Settings(app_env="test")
    return PlaylistsService(
        db_session=db_session,
        playlists_repo=playlists_repo or PlaylistsRepository(db_session),
        catalog_repo=catalog_repo or CatalogRepository(db_session),
        settings=effective_settings,
    )


async def _assert_playlist_unlocked(db_engine: AsyncEngine, playlist_id: uuid.UUID) -> None:
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as verifier_session:
        locked = await verifier_session.scalar(
            select(Playlist).where(Playlist.id == playlist_id).with_for_update(nowait=True)
        )
        assert locked is not None


async def _count_tracks(db_session: AsyncSession, playlist_id: uuid.UUID) -> int:
    count = await db_session.scalar(
        select(func.count())
        .select_from(PlaylistTrack)
        .where(PlaylistTrack.playlist_id == playlist_id)
    )
    return int(count or 0)


async def _get_playlist_fresh(db_session: AsyncSession, playlist_id: uuid.UUID) -> Playlist:
    playlist = await db_session.scalar(
        select(Playlist).where(Playlist.id == playlist_id).execution_options(populate_existing=True)
    )
    assert playlist is not None
    return playlist


async def _create_user(db_session: AsyncSession, label: str = "user") -> User:
    user = User(
        email=f"{label}-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="argon2-placeholder-hash",
        display_name=f"Display {label}",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


# ---------------------------------------------------------------------------
# Creation, quota, autobegin transactions, and concurrency
# ---------------------------------------------------------------------------


async def test_create_playlist_success_duplicate_names_and_missing_owner(
    db_session: AsyncSession,
) -> None:
    owner = await _create_user(db_session, "create-owner")
    service = _build_service(db_session)

    first = await service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(
            name="  Roadtrip Mix  ",
            description="  Night drive  ",
            visibility="private",
        ),
    )
    second = await service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(
            name="Roadtrip Mix",
            visibility="public",
        ),
    )

    assert first.id != second.id
    assert first.owner_id == owner.id
    assert first.owner_display_name == owner.display_name
    assert first.name == "Roadtrip Mix"
    assert first.description == "Night drive"
    assert first.visibility == "private"
    assert first.is_owner is True
    assert first.track_count == 0
    assert first.tracks == []
    assert first.created_at.tzinfo is not None
    assert first.updated_at.tzinfo is not None

    assert second.name == "Roadtrip Mix"
    assert second.visibility == "public"
    assert second.description is None

    with pytest.raises(AppError) as missing_exc:
        await service.create_playlist(
            owner_id=uuid.uuid4(),
            request=PlaylistCreateRequest(name="Orphan"),
        )
    assert missing_exc.value.status_code == 404
    assert missing_exc.value.code == "user_not_found"

    total = await db_session.scalar(select(func.count(Playlist.id)))
    assert total == 2


async def test_create_playlist_quota_rolls_back_and_releases_user_lock(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    owner = await _create_user(db_session, "quota-owner")
    owner_id = owner.id
    service = _build_service(
        db_session,
        settings=Settings(app_env="test", max_playlists_per_user=2),
    )

    await service.create_playlist(owner_id=owner_id, request=PlaylistCreateRequest(name="One"))
    await service.create_playlist(owner_id=owner_id, request=PlaylistCreateRequest(name="Two"))

    with pytest.raises(AppError) as exc_info:
        await service.create_playlist(
            owner_id=owner_id,
            request=PlaylistCreateRequest(name="Three"),
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "playlist_limit_exceeded"

    # Verify the FOR UPDATE lock on users was released immediately by rollback.
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as verifier_session:
        locked_user = await verifier_session.scalar(
            select(User).where(User.id == owner_id).with_for_update(nowait=True)
        )
        assert locked_user is not None
        assert (
            await verifier_session.scalar(
                select(func.count(Playlist.id)).where(Playlist.owner_id == owner_id)
            )
            == 2
        )


async def test_authenticated_autobegun_session_mutations_succeed_without_error(
    db_session: AsyncSession,
) -> None:
    owner = await _create_user(db_session, "autobegin")
    raw_token = generate_session_token()
    now = datetime.now(UTC)
    auth_sess = Session(
        user_id=owner.id,
        token_hash=hash_session_token(raw_token),
        created_at=now,
        expires_at=now + timedelta(hours=24),
        last_seen_at=now,
        revoked_at=None,
    )
    db_session.add(auth_sess)
    await db_session.commit()

    # Simulate AuthService.resolve_session leaving an active autobegun transaction (< 300s).
    auth_service = AuthService(
        repo=AuthRepository(db_session),
        db_session=db_session,
        password_service=Argon2PasswordService(
            time_cost=2,
            memory_cost=19456,
            parallelism=1,
            max_concurrency=2,
            acquire_timeout_seconds=2.0,
            execution_timeout_seconds=5.0,
        ),
        settings=Settings(app_env="test"),
    )
    resolved = await auth_service.resolve_session(raw_token)
    assert resolved is not None
    assert db_session.in_transaction() is True

    service = _build_service(db_session)
    created = await service.create_playlist(
        owner_id=resolved.user.id,
        request=PlaylistCreateRequest(name="Autobegin Mix"),
    )
    assert created.name == "Autobegin Mix"

    assert await auth_service.resolve_session(raw_token) is not None
    assert db_session.in_transaction() is True
    updated = await service.update_playlist(
        playlist_id=created.id,
        actor_id=resolved.user.id,
        request=PlaylistUpdateRequest.model_validate({"name": "Autobegin Updated"}),
    )
    assert updated.name == "Autobegin Updated"

    assert await auth_service.resolve_session(raw_token) is not None
    assert db_session.in_transaction() is True
    await service.delete_playlist(playlist_id=created.id, actor_id=resolved.user.id)

    remaining = await db_session.scalar(select(Playlist).where(Playlist.id == created.id))
    assert remaining is None


async def test_concurrent_playlist_creation_enforces_quota_atomically(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    owner = await _create_user(db_session, "concurrent-quota")
    db_session.add_all(
        [Playlist(owner_id=owner.id, name=f"Seed {i}", visibility="private") for i in range(99)]
    )
    await db_session.commit()

    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    settings = Settings(app_env="test", max_playlists_per_user=100)

    async def _attempt_create(idx: int) -> str:
        async with session_factory() as worker_session:
            worker_service = _build_service(worker_session, settings=settings)
            try:
                await worker_service.create_playlist(
                    owner_id=owner.id,
                    request=PlaylistCreateRequest(name=f"Concurrent {idx}"),
                )
                return "created"
            except AppError as exc:
                assert exc.status_code == 409
                assert exc.code == "playlist_limit_exceeded"
                return "conflict"

    outcomes = await asyncio.gather(*(_attempt_create(i) for i in range(6)))
    assert outcomes.count("created") == 1
    assert outcomes.count("conflict") == 5

    final_count = await db_session.scalar(
        select(func.count(Playlist.id)).where(Playlist.owner_id == owner.id)
    )
    assert final_count == 100


# ---------------------------------------------------------------------------
# Owned listing
# ---------------------------------------------------------------------------


async def test_list_owned_playlists_isolation_ordering_pagination_and_published_counts(
    db_session: AsyncSession,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner_a = await _create_user(db_session, "list-a")
    owner_b = await _create_user(db_session, "list-b")

    t_pub_1 = _id("track:1")
    t_pub_2 = _id("track:2")
    t_draft = _id("track:10-draft")
    t_archived = _id("track:9-archived")

    newer = datetime(2026, 2, 1, 12, 0, 0, tzinfo=UTC)
    tie_ts = newer - timedelta(hours=1)
    id_tie_1 = uuid.UUID("00000000-0000-4000-8000-000000000001")
    id_tie_2 = uuid.UUID("00000000-0000-4000-8000-000000000002")

    p_newest = Playlist(
        owner_id=owner_a.id,
        name="Newest With Mixed Tracks",
        visibility="public",
        created_at=newer,
        updated_at=newer,
    )
    p_tie_low = Playlist(
        id=id_tie_1,
        owner_id=owner_a.id,
        name="Tie Low",
        visibility="private",
        created_at=tie_ts,
        updated_at=tie_ts,
    )
    p_tie_high = Playlist(
        id=id_tie_2,
        owner_id=owner_a.id,
        name="Tie High Empty",
        visibility="private",
        created_at=tie_ts,
        updated_at=tie_ts,
    )
    p_other = Playlist(
        owner_id=owner_b.id,
        name="Owner B Playlist",
        visibility="public",
        created_at=newer + timedelta(hours=1),
        updated_at=newer + timedelta(hours=1),
    )
    db_session.add_all([p_newest, p_tie_low, p_tie_high, p_other])
    await db_session.flush()

    db_session.add_all(
        [
            PlaylistTrack(playlist_id=p_newest.id, track_id=t_pub_1, position=0),
            PlaylistTrack(playlist_id=p_newest.id, track_id=t_pub_2, position=1),
            PlaylistTrack(playlist_id=p_newest.id, track_id=t_draft, position=2),
            PlaylistTrack(playlist_id=p_newest.id, track_id=t_archived, position=3),
            PlaylistTrack(playlist_id=p_tie_low.id, track_id=t_archived, position=0),
        ]
    )
    await db_session.commit()

    # Clear ORM session to verify no lazy-load on owner or tracks is triggered.
    db_session.expunge_all()

    service = _build_service(db_session)
    page1 = await service.list_owned_playlists(
        owner_id=owner_a.id,
        owner_display_name="Authoritative Display A",
        page=1,
        page_size=2,
    )
    assert page1.total == 3
    assert page1.page == 1
    assert page1.page_size == 2
    assert [item.id for item in page1.items] == [p_newest.id, id_tie_1]
    assert all(item.is_owner is True for item in page1.items)
    assert all(item.owner_display_name == "Authoritative Display A" for item in page1.items)
    assert page1.items[0].track_count == 2  # excludes draft and archived tracks
    assert page1.items[1].track_count == 0  # archived-only playlist has 0 visible tracks

    page2 = await service.list_owned_playlists(
        owner_id=owner_a.id,
        owner_display_name="Authoritative Display A",
        page=2,
        page_size=2,
    )
    assert page2.total == 3
    assert [item.id for item in page2.items] == [id_tie_2]
    assert page2.items[0].track_count == 0

    # Read-only listing must not commit an active transaction.
    assert db_session.in_transaction() is True
    await db_session.rollback()


# ---------------------------------------------------------------------------
# Detail reads & visibility rules
# ---------------------------------------------------------------------------


async def test_get_playlist_visibility_published_tracks_positions_and_eager_loading(
    db_session: AsyncSession,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "detail-owner")
    other = await _create_user(db_session, "detail-other")

    private_pl = Playlist(owner_id=owner.id, name="Private Set", visibility="private")
    public_pl = Playlist(owner_id=owner.id, name="Public Set", visibility="public")
    db_session.add_all([private_pl, public_pl])
    await db_session.flush()

    t1 = _id("track:1")
    t2 = _id("track:2")  # multi-artist featured track with album + genres
    t_draft = _id("track:10-draft")
    t_archived = _id("track:9-archived")

    # Sparse non-zero database positions; visible tracks must preserve [2, 7] order.
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=public_pl.id, track_id=t2, position=7, added_by=owner.id),
            PlaylistTrack(
                playlist_id=public_pl.id, track_id=t_archived, position=4, added_by=owner.id
            ),
            PlaylistTrack(playlist_id=public_pl.id, track_id=t1, position=2, added_by=owner.id),
            PlaylistTrack(
                playlist_id=public_pl.id, track_id=t_draft, position=0, added_by=owner.id
            ),
            PlaylistTrack(playlist_id=private_pl.id, track_id=t1, position=5, added_by=owner.id),
        ]
    )
    await db_session.commit()
    db_session.expunge_all()

    service = _build_service(db_session)

    # Owner reads both private and public playlists with is_owner=True.
    owner_private = await service.get_playlist(playlist_id=private_pl.id, viewer_id=owner.id)
    assert owner_private.is_owner is True
    assert owner_private.owner_display_name == owner.display_name
    assert [item.track.id for item in owner_private.tracks] == [t1]
    assert [item.position for item in owner_private.tracks] == [5]
    assert owner_private.track_count == 1

    owner_public = await service.get_playlist(playlist_id=public_pl.id, viewer_id=owner.id)
    assert owner_public.is_owner is True
    assert [item.track.id for item in owner_public.tracks] == [t1, t2]
    assert [item.position for item in owner_public.tracks] == [2, 7]
    assert owner_public.track_count == 2
    assert len(owner_public.tracks[1].track.artists) == 2
    assert len(owner_public.tracks[1].track.genres) >= 1
    assert owner_public.tracks[1].track.album.title

    # Anonymous and non-owner can read public playlists with is_owner=False.
    anon_public = await service.get_playlist(playlist_id=public_pl.id, viewer_id=None)
    assert anon_public.is_owner is False
    assert [item.track.id for item in anon_public.tracks] == [t1, t2]

    other_public = await service.get_playlist(playlist_id=public_pl.id, viewer_id=other.id)
    assert other_public.is_owner is False

    # Anonymous, non-owner private, and missing UUID raise identical 404 playlist_not_found.
    for target_id, viewer in (
        (private_pl.id, None),
        (private_pl.id, other.id),
        (uuid.uuid4(), None),
        (uuid.uuid4(), owner.id),
    ):
        with pytest.raises(AppError) as err:
            await service.get_playlist(playlist_id=target_id, viewer_id=viewer)
        assert err.value.status_code == 404
        assert err.value.code == "playlist_not_found"
        assert err.value.message == "Playlist not found"

    assert db_session.in_transaction() is True
    await db_session.rollback()


# ---------------------------------------------------------------------------
# Update & Delete authorization, timestamps, cascades, and lock release
# ---------------------------------------------------------------------------


async def test_update_playlist_partial_clear_authoritative_timestamp_and_authz(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "upd-owner")
    other = await _create_user(db_session, "upd-other")
    owner_id = owner.id
    other_id = other.id
    service = _build_service(db_session)

    # Empty PATCH is rejected by Slice A schema validation.
    with pytest.raises(ValidationError):
        PlaylistUpdateRequest.model_validate({})

    created = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(
            name="Initial Name",
            description="Initial Notes",
            visibility="private",
        ),
    )
    t1 = _id("track:1")
    db_session.add(PlaylistTrack(playlist_id=created.id, track_id=t1, position=0))
    await db_session.commit()

    # Backdate updated_at deterministically so the explicit bump is strictly observable.
    earlier = datetime(2025, 1, 1, 0, 0, 0, tzinfo=UTC)
    row = await db_session.get(Playlist, created.id)
    assert row is not None
    row.updated_at = earlier
    await db_session.commit()

    # Description-only PATCH clears description while leaving name & visibility intact.
    cleared = await service.update_playlist(
        playlist_id=created.id,
        actor_id=owner_id,
        request=PlaylistUpdateRequest.model_validate({"description": None}),
    )
    assert cleared.name == "Initial Name"
    assert cleared.visibility == "private"
    assert cleared.description is None
    assert cleared.updated_at > earlier
    assert cleared.track_count == 1
    assert [item.track.id for item in cleared.tracks] == [t1]

    # Update name & visibility cleanly.
    published = await service.update_playlist(
        playlist_id=created.id,
        actor_id=owner_id,
        request=PlaylistUpdateRequest.model_validate(
            {"name": "Public Mix", "visibility": "public"}
        ),
    )
    assert published.name == "Public Mix"
    assert published.visibility == "public"
    assert published.description is None

    # Non-owner on public playlist fails with 403 and releases lock; private/missing get 404.
    with pytest.raises(AppError) as pub_err:
        await service.update_playlist(
            playlist_id=created.id,
            actor_id=other_id,
            request=PlaylistUpdateRequest.model_validate({"name": "Hijack"}),
        )
    assert pub_err.value.status_code == 403
    assert pub_err.value.code == "playlist_forbidden"

    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as verifier_session:
        locked = await verifier_session.scalar(
            select(Playlist).where(Playlist.id == created.id).with_for_update(nowait=True)
        )
        assert locked is not None
        assert locked.name == "Public Mix"

    priv = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Hidden", visibility="private"),
    )
    for target_id in (priv.id, uuid.uuid4()):
        with pytest.raises(AppError) as priv_err:
            await service.update_playlist(
                playlist_id=target_id,
                actor_id=other_id,
                request=PlaylistUpdateRequest.model_validate({"name": "Probe"}),
            )
        assert priv_err.value.status_code == 404
        assert priv_err.value.code == "playlist_not_found"


async def test_delete_playlist_cascades_authz_and_releases_locks(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "del-owner")
    other = await _create_user(db_session, "del-other")
    owner_id = owner.id
    other_id = other.id
    service = _build_service(db_session)

    priv = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Private Del", visibility="private"),
    )
    pub = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Public Del", visibility="public"),
    )

    db_session.add_all(
        [
            PlaylistTrack(playlist_id=priv.id, track_id=_id("track:1"), position=0),
            PlaylistTrack(playlist_id=pub.id, track_id=_id("track:2"), position=0),
            PlaylistTrack(playlist_id=pub.id, track_id=_id("track:9-archived"), position=1),
        ]
    )
    await db_session.commit()

    # Non-owner checks: private/missing -> 404; public -> 403 and releases lock.
    for target_id in (priv.id, uuid.uuid4()):
        with pytest.raises(AppError) as err:
            await service.delete_playlist(playlist_id=target_id, actor_id=other_id)
        assert err.value.status_code == 404
        assert err.value.code == "playlist_not_found"

    with pytest.raises(AppError) as pub_err:
        await service.delete_playlist(playlist_id=pub.id, actor_id=other_id)
    assert pub_err.value.status_code == 403
    assert pub_err.value.code == "playlist_forbidden"

    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as verifier_session:
        locked = await verifier_session.scalar(
            select(Playlist).where(Playlist.id == pub.id).with_for_update(nowait=True)
        )
        assert locked is not None

    # Owner deletes both playlists; DB ON DELETE CASCADE clears playlist_tracks cleanly.
    await service.delete_playlist(playlist_id=priv.id, actor_id=owner_id)
    await service.delete_playlist(playlist_id=pub.id, actor_id=owner_id)

    remaining_playlists = await db_session.scalar(
        select(func.count(Playlist.id)).where(Playlist.owner_id == owner_id)
    )
    remaining_tracks = await db_session.scalar(
        select(func.count(PlaylistTrack.track_id)).where(
            PlaylistTrack.playlist_id.in_([priv.id, pub.id])
        )
    )
    assert remaining_playlists == 0
    assert remaining_tracks == 0


# ---------------------------------------------------------------------------
# Membership addition, authz order, capacity, overflow, removal, and FK race
# ---------------------------------------------------------------------------


async def test_add_track_to_playlist_success_and_updated_at_bump(
    db_session: AsyncSession,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "add-owner")
    service = _build_service(db_session)

    created = await service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(name="Listening Queue", visibility="private"),
    )
    earlier = datetime(2025, 1, 1, 0, 0, 0, tzinfo=UTC)
    row = await db_session.get(Playlist, created.id)
    assert row is not None
    row.updated_at = earlier
    await db_session.commit()

    t1 = _id("track:1")
    t2 = _id("track:2")

    first = await service.add_track_to_playlist(
        playlist_id=created.id,
        actor_id=owner.id,
        track_id=t1,
    )
    assert first.position == 0
    assert first.track.id == t1
    assert first.track.album.title
    assert len(first.track.artists) >= 1
    assert len(first.track.genres) >= 1
    assert first.added_at.tzinfo is not None

    stored_first = await db_session.scalar(
        select(PlaylistTrack).where(
            PlaylistTrack.playlist_id == created.id,
            PlaylistTrack.track_id == t1,
        )
    )
    assert stored_first is not None
    assert stored_first.added_by == owner.id
    assert stored_first.added_at == first.added_at

    pl_after_first = await _get_playlist_fresh(db_session, created.id)
    assert pl_after_first.updated_at > earlier

    second = await service.add_track_to_playlist(
        playlist_id=created.id,
        actor_id=owner.id,
        track_id=t2,
    )
    assert second.position == 1
    assert second.track.id == t2
    assert len(second.track.artists) == 2


async def test_add_track_authorization_precedes_catalog_lookup_and_releases_lock(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "authz-add-owner")
    visitor = await _create_user(db_session, "authz-add-visitor")
    owner_id = owner.id
    visitor_id = visitor.id

    setup_service = _build_service(db_session)
    pub = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Public List", visibility="public"),
    )
    priv = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Private List", visibility="private"),
    )

    class _SpyCatalogRepository(CatalogRepository):
        def __init__(self, session: AsyncSession) -> None:
            super().__init__(session)
            self.calls: list[uuid.UUID] = []

        async def get_published_track(self, track_id: uuid.UUID) -> Track | None:
            self.calls.append(track_id)
            return await super().get_published_track(track_id)

    spy_catalog = _SpyCatalogRepository(db_session)
    service = _build_service(db_session, catalog_repo=spy_catalog)

    for target_track in (uuid.uuid4(), _id("track:10-draft"), _id("track:9-archived")):
        with pytest.raises(AppError) as pub_err:
            await service.add_track_to_playlist(
                playlist_id=pub.id,
                actor_id=visitor_id,
                track_id=target_track,
            )
        assert pub_err.value.status_code == 403
        assert pub_err.value.code == "playlist_forbidden"
        await _assert_playlist_unlocked(db_engine, pub.id)

    with pytest.raises(AppError) as priv_err:
        await service.add_track_to_playlist(
            playlist_id=priv.id,
            actor_id=visitor_id,
            track_id=uuid.uuid4(),
        )
    assert priv_err.value.status_code == 404
    assert priv_err.value.code == "playlist_not_found"
    await _assert_playlist_unlocked(db_engine, priv.id)

    with pytest.raises(AppError) as missing_err:
        await service.add_track_to_playlist(
            playlist_id=uuid.uuid4(),
            actor_id=visitor_id,
            track_id=_id("track:1"),
        )
    assert missing_err.value.status_code == 404
    assert missing_err.value.code == "playlist_not_found"

    assert spy_catalog.calls == []


async def test_add_track_rejects_unpublished_or_missing_tracks_without_mutation(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "pub-req-owner")
    owner_id = owner.id
    service = _build_service(db_session)

    playlist = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Strict Published", visibility="private"),
    )
    earlier = datetime(2025, 1, 1, 0, 0, 0, tzinfo=UTC)
    row = await _get_playlist_fresh(db_session, playlist.id)
    row.updated_at = earlier
    await db_session.commit()

    for bad_track_id in (_id("track:10-draft"), _id("track:9-archived"), uuid.uuid4()):
        with pytest.raises(AppError) as err:
            await service.add_track_to_playlist(
                playlist_id=playlist.id,
                actor_id=owner_id,
                track_id=bad_track_id,
            )
        assert err.value.status_code == 404
        assert err.value.code == "track_not_found"
        await _assert_playlist_unlocked(db_engine, playlist.id)

    refreshed = await _get_playlist_fresh(db_session, playlist.id)
    assert refreshed.updated_at == earlier
    assert await _count_tracks(db_session, playlist.id) == 0


async def test_add_track_duplicate_pk_maps_409_and_unrelated_integrity_propagates(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "dup-owner")
    owner_id = owner.id
    service = _build_service(db_session)

    playlist = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="No Dupes", visibility="private"),
    )
    t1 = _id("track:1")
    await service.add_track_to_playlist(playlist_id=playlist.id, actor_id=owner_id, track_id=t1)

    locked_before = datetime(2025, 1, 2, 0, 0, 0, tzinfo=UTC)
    row = await _get_playlist_fresh(db_session, playlist.id)
    row.updated_at = locked_before
    await db_session.commit()

    with pytest.raises(AppError) as dup_err:
        await service.add_track_to_playlist(playlist_id=playlist.id, actor_id=owner_id, track_id=t1)
    assert dup_err.value.status_code == 409
    assert dup_err.value.code == "playlist_track_exists"
    await _assert_playlist_unlocked(db_engine, playlist.id)

    assert await _count_tracks(db_session, playlist.id) == 1
    row_after_dup = await _get_playlist_fresh(db_session, playlist.id)
    assert row_after_dup.updated_at == locked_before

    # Simulate an unrelated unique constraint violation (uq_playlist_tracks_playlist_id_position).
    class _CollidingPositionRepo(PlaylistsRepository):
        async def get_max_track_position(self, playlist_id: uuid.UUID) -> int | None:
            return -1  # forces next_pos=0, colliding with existing position=0

    colliding_service = _build_service(
        db_session,
        playlists_repo=_CollidingPositionRepo(db_session),
    )
    with pytest.raises(IntegrityError) as pos_exc:
        await colliding_service.add_track_to_playlist(
            playlist_id=playlist.id,
            actor_id=owner_id,
            track_id=_id("track:2"),
        )
    assert getattr(pos_exc.value.orig, "sqlstate", None) == "23505"
    await _assert_playlist_unlocked(db_engine, playlist.id)

    row_after_collision = await _get_playlist_fresh(db_session, playlist.id)
    assert row_after_collision.updated_at == locked_before


async def test_add_track_enforces_physical_capacity_including_hidden_rows(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "cap-owner")
    service = _build_service(
        db_session,
        settings=Settings(app_env="test", max_playlist_tracks=3),
    )

    playlist = await service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(name="Capped List", visibility="private"),
    )
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=_id("track:1"), position=0),
            PlaylistTrack(playlist_id=playlist.id, track_id=_id("track:10-draft"), position=1),
            PlaylistTrack(playlist_id=playlist.id, track_id=_id("track:9-archived"), position=2),
        ]
    )
    await db_session.flush()
    earlier = datetime(2025, 1, 3, 0, 0, 0, tzinfo=UTC)
    row = await _get_playlist_fresh(db_session, playlist.id)
    row.updated_at = earlier
    await db_session.commit()

    with pytest.raises(AppError) as cap_err:
        await service.add_track_to_playlist(
            playlist_id=playlist.id,
            actor_id=owner.id,
            track_id=_id("track:2"),
        )
    assert cap_err.value.status_code == 409
    assert cap_err.value.code == "playlist_track_limit_exceeded"
    await _assert_playlist_unlocked(db_engine, playlist.id)

    assert await _count_tracks(db_session, playlist.id) == 3
    refreshed = await _get_playlist_fresh(db_session, playlist.id)
    assert refreshed.updated_at == earlier


async def test_add_track_sparse_positions_max_plus_one_and_overflow_bounds(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "pos-owner")
    owner_id = owner.id
    service = _build_service(db_session)

    playlist = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Sparse Positions", visibility="private"),
    )
    t1, t2, t3, t4, t5, t6 = (
        _id("track:1"),
        _id("track:2"),
        _id("track:3"),
        _id("track:4"),
        _id("track:5"),
        _id("track:6"),
    )

    i1 = await service.add_track_to_playlist(
        playlist_id=playlist.id, actor_id=owner_id, track_id=t1
    )
    i2 = await service.add_track_to_playlist(
        playlist_id=playlist.id, actor_id=owner_id, track_id=t2
    )
    i3 = await service.add_track_to_playlist(
        playlist_id=playlist.id, actor_id=owner_id, track_id=t3
    )
    assert [i1.position, i2.position, i3.position] == [0, 1, 2]

    # Deleting middle track leaves [0, 2]; next append must allocate MAX(position)+1 = 3.
    await service.remove_track_from_playlist(
        playlist_id=playlist.id, actor_id=owner_id, track_id=t2
    )
    i4 = await service.add_track_to_playlist(
        playlist_id=playlist.id, actor_id=owner_id, track_id=t4
    )
    assert i4.position == 3

    # Position boundary: MAX_SAFE_PLAYLIST_POSITION (1_073_741_823) is allowed.
    pt_row = await db_session.scalar(
        select(PlaylistTrack).where(
            PlaylistTrack.playlist_id == playlist.id,
            PlaylistTrack.track_id == t4,
        )
    )
    assert pt_row is not None
    pt_row.position = MAX_SAFE_PLAYLIST_POSITION - 1
    await db_session.commit()

    boundary_item = await service.add_track_to_playlist(
        playlist_id=playlist.id,
        actor_id=owner_id,
        track_id=t5,
    )
    assert boundary_item.position == MAX_SAFE_PLAYLIST_POSITION

    # Next append (1_073_741_824) rejects cleanly without modifying rows or updated_at.
    ts_at_max = datetime(2025, 1, 4, 0, 0, 0, tzinfo=UTC)
    pl_row = await _get_playlist_fresh(db_session, playlist.id)
    pl_row.updated_at = ts_at_max
    await db_session.commit()

    with pytest.raises(AppError) as overflow_err:
        await service.add_track_to_playlist(
            playlist_id=playlist.id,
            actor_id=owner_id,
            track_id=t6,
        )
    assert overflow_err.value.status_code == 409
    assert overflow_err.value.code == "playlist_position_space_exhausted"
    await _assert_playlist_unlocked(db_engine, playlist.id)

    # Even with an existing PG_INT4_MAX (2_147_483_647) row, Python arithmetic avoids SQL overflow.
    pt_max = await db_session.scalar(
        select(PlaylistTrack).where(
            PlaylistTrack.playlist_id == playlist.id,
            PlaylistTrack.track_id == t5,
        )
    )
    assert pt_max is not None
    pt_max.position = PG_INT4_MAX
    await db_session.commit()

    with pytest.raises(AppError) as int4_err:
        await service.add_track_to_playlist(
            playlist_id=playlist.id,
            actor_id=owner_id,
            track_id=t6,
        )
    assert int4_err.value.status_code == 409
    assert int4_err.value.code == "playlist_position_space_exhausted"
    await _assert_playlist_unlocked(db_engine, playlist.id)

    pl_final = await _get_playlist_fresh(db_session, playlist.id)
    assert pl_final.updated_at == ts_at_max
    assert await _count_tracks(db_session, playlist.id) == 4


async def test_remove_track_published_hidden_idempotent_and_authz(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "rem-owner")
    visitor = await _create_user(db_session, "rem-visitor")
    owner_id = owner.id
    visitor_id = visitor.id
    service = _build_service(db_session)

    pub = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Removable Set", visibility="public"),
    )
    priv = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Private Set", visibility="private"),
    )

    t_pub = _id("track:1")
    t_keep = _id("track:2")
    t_draft = _id("track:10-draft")
    t_archived = _id("track:9-archived")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=pub.id, track_id=t_pub, position=0),
            PlaylistTrack(playlist_id=pub.id, track_id=t_draft, position=1),
            PlaylistTrack(playlist_id=pub.id, track_id=t_archived, position=2),
            PlaylistTrack(playlist_id=pub.id, track_id=t_keep, position=5),
            PlaylistTrack(playlist_id=priv.id, track_id=t_pub, position=0),
        ]
    )
    await db_session.commit()

    # Non-owner authorization: public -> 403, private/missing -> 404; locks released; rows intact.
    with pytest.raises(AppError) as pub_err:
        await service.remove_track_from_playlist(
            playlist_id=pub.id,
            actor_id=visitor_id,
            track_id=t_pub,
        )
    assert pub_err.value.status_code == 403
    assert pub_err.value.code == "playlist_forbidden"
    await _assert_playlist_unlocked(db_engine, pub.id)

    for hidden_id in (priv.id, uuid.uuid4()):
        with pytest.raises(AppError) as priv_err:
            await service.remove_track_from_playlist(
                playlist_id=hidden_id,
                actor_id=visitor_id,
                track_id=t_pub,
            )
        assert priv_err.value.status_code == 404
        assert priv_err.value.code == "playlist_not_found"
    await _assert_playlist_unlocked(db_engine, priv.id)

    # Owner removes published, draft, and archived rows; each actual delete bumps updated_at.
    for target in (t_pub, t_draft, t_archived):
        earlier = datetime(2025, 1, 5, 0, 0, 0, tzinfo=UTC)
        pl_row = await _get_playlist_fresh(db_session, pub.id)
        pl_row.updated_at = earlier
        await db_session.commit()

        await service.remove_track_from_playlist(
            playlist_id=pub.id,
            actor_id=owner_id,
            track_id=target,
        )
        pl_after = await _get_playlist_fresh(db_session, pub.id)
        assert pl_after.updated_at > earlier

    remaining_pub = (
        await db_session.scalars(select(PlaylistTrack).where(PlaylistTrack.playlist_id == pub.id))
    ).all()
    assert [(r.track_id, r.position) for r in remaining_pub] == [(t_keep, 5)]

    # Idempotent no-op delete (already removed + nonexistent track) preserves updated_at exactly.
    frozen_ts = datetime(2025, 1, 6, 0, 0, 0, tzinfo=UTC)
    pl_frozen = await _get_playlist_fresh(db_session, pub.id)
    pl_frozen.updated_at = frozen_ts
    await db_session.commit()

    await service.remove_track_from_playlist(
        playlist_id=pub.id,
        actor_id=owner_id,
        track_id=t_pub,
    )
    await service.remove_track_from_playlist(
        playlist_id=pub.id,
        actor_id=owner_id,
        track_id=uuid.uuid4(),
    )

    pl_after_noop = await _get_playlist_fresh(db_session, pub.id)
    assert pl_after_noop.updated_at == frozen_ts

    # Unrelated playlist membership remains untouched.
    priv_rows = (
        await db_session.scalars(select(PlaylistTrack).where(PlaylistTrack.playlist_id == priv.id))
    ).all()
    assert [(r.track_id, r.position) for r in priv_rows] == [(t_pub, 0)]


async def test_add_track_concurrent_hard_delete_propagates_fk_23503(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "fk-race-owner")
    base_service = _build_service(db_session)

    playlist = await base_service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(name="FK Race", visibility="private"),
    )
    frozen_ts = datetime(2025, 1, 7, 0, 0, 0, tzinfo=UTC)
    row = await _get_playlist_fresh(db_session, playlist.id)
    row.updated_at = frozen_ts
    await db_session.commit()

    target_track_id = _id("track:1")
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    class _ConcurrentDeleteAfterLookupCatalog(CatalogRepository):
        async def get_published_track(self, track_id: uuid.UUID) -> Track | None:
            track = await super().get_published_track(track_id)
            if track is not None and track_id == target_track_id:
                async with session_factory() as deleter_session:
                    await deleter_session.execute(delete(Track).where(Track.id == track_id))
                    await deleter_session.commit()
            return track

    race_service = _build_service(
        db_session,
        catalog_repo=_ConcurrentDeleteAfterLookupCatalog(db_session),
    )

    with pytest.raises(IntegrityError) as fk_exc:
        await race_service.add_track_to_playlist(
            playlist_id=playlist.id,
            actor_id=owner.id,
            track_id=target_track_id,
        )
    assert getattr(fk_exc.value.orig, "sqlstate", None) == "23503"
    await _assert_playlist_unlocked(db_engine, playlist.id)

    assert await _count_tracks(db_session, playlist.id) == 0
    refreshed = await _get_playlist_fresh(db_session, playlist.id)
    assert refreshed.updated_at == frozen_ts


# ---------------------------------------------------------------------------
# Slice C2: Reordering, exact-set validation, overflow, rollback, concurrency
# ---------------------------------------------------------------------------


async def _get_track_positions(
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


async def test_reorder_tracks_persists_dense_order_and_returns_fresh_detail(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "reorder-owner")
    service = _build_service(db_session)

    created = await service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(name="Reorder Mix", visibility="private"),
    )
    t1, t2, t3 = _id("track:1"), _id("track:2"), _id("track:3")
    await service.add_track_to_playlist(playlist_id=created.id, actor_id=owner.id, track_id=t1)
    await service.add_track_to_playlist(playlist_id=created.id, actor_id=owner.id, track_id=t2)
    await service.add_track_to_playlist(playlist_id=created.id, actor_id=owner.id, track_id=t3)

    # Load PlaylistTrack ORM instances into db_session identity map without expunging
    # to verify list_published_playlist_tracks uses populate_existing=True after Core UPDATEs.
    cached_rows = (
        await db_session.scalars(
            select(PlaylistTrack).where(PlaylistTrack.playlist_id == created.id)
        )
    ).all()
    assert len(cached_rows) == 3

    earlier = datetime(2025, 1, 10, 0, 0, 0, tzinfo=UTC)
    pl_row = await _get_playlist_fresh(db_session, created.id)
    pl_row.updated_at = earlier
    await db_session.commit()

    detail = await service.reorder_playlist_tracks(
        playlist_id=created.id,
        actor_id=owner.id,
        request=PlaylistReorderRequest(track_ids=[t3, t1, t2]),
    )

    assert detail.id == created.id
    assert detail.owner_id == owner.id
    assert detail.owner_display_name == owner.display_name
    assert detail.is_owner is True
    assert detail.track_count == 3
    assert [(item.track.id, item.position) for item in detail.tracks] == [
        (t3, 0),
        (t1, 1),
        (t2, 2),
    ]
    assert len(detail.tracks[2].track.artists) == 2
    assert len(detail.tracks[2].track.genres) >= 1
    assert detail.tracks[2].track.album.title
    assert detail.updated_at > earlier

    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as verifier_session:
        assert await _get_track_positions(verifier_session, created.id) == [
            (t3, 0),
            (t1, 1),
            (t2, 2),
        ]
        persisted = await _get_playlist_fresh(verifier_session, created.id)
        assert persisted.updated_at == detail.updated_at


async def test_reorder_sparse_and_single_track_compaction(
    db_session: AsyncSession,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "sparse-reorder-owner")
    service = _build_service(db_session)

    sparse_pl = await service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(name="Sparse", visibility="private"),
    )
    single_pl = await service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(name="Single", visibility="private"),
    )
    t1, t2, t3, t4 = _id("track:1"), _id("track:2"), _id("track:3"), _id("track:4")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=sparse_pl.id, track_id=t1, position=2),
            PlaylistTrack(playlist_id=sparse_pl.id, track_id=t2, position=9),
            PlaylistTrack(playlist_id=sparse_pl.id, track_id=t3, position=42),
            PlaylistTrack(playlist_id=single_pl.id, track_id=t1, position=7),
        ]
    )
    await db_session.flush()
    earlier = datetime(2025, 1, 11, 0, 0, 0, tzinfo=UTC)
    for pid in (sparse_pl.id, single_pl.id):
        row = await _get_playlist_fresh(db_session, pid)
        row.updated_at = earlier
    await db_session.commit()

    sparse_detail = await service.reorder_playlist_tracks(
        playlist_id=sparse_pl.id,
        actor_id=owner.id,
        request=PlaylistReorderRequest(track_ids=[t2, t3, t1]),
    )
    assert [(item.track.id, item.position) for item in sparse_detail.tracks] == [
        (t2, 0),
        (t3, 1),
        (t1, 2),
    ]
    assert sparse_detail.updated_at > earlier
    assert await _get_track_positions(db_session, sparse_pl.id) == [(t2, 0), (t3, 1), (t1, 2)]

    # Subsequent append uses compacted MAX(position)+1 = 3.
    appended = await service.add_track_to_playlist(
        playlist_id=sparse_pl.id,
        actor_id=owner.id,
        track_id=t4,
    )
    assert appended.position == 3

    single_detail = await service.reorder_playlist_tracks(
        playlist_id=single_pl.id,
        actor_id=owner.id,
        request=PlaylistReorderRequest(track_ids=[t1]),
    )
    assert [(item.track.id, item.position) for item in single_detail.tracks] == [(t1, 0)]
    assert single_detail.updated_at > earlier
    assert await _get_track_positions(db_session, single_pl.id) == [(t1, 0)]


async def test_reorder_exact_set_validation_and_duplicate_rejection(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "exact-set-owner")
    owner_id = owner.id
    service = _build_service(db_session)

    playlist = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Exact Set", visibility="private"),
    )
    t1, t2, t3 = _id("track:1"), _id("track:2"), _id("track:3")
    t_draft = _id("track:10-draft")
    t_archived = _id("track:9-archived")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=t1, position=1),
            PlaylistTrack(playlist_id=playlist.id, track_id=t_archived, position=3),
            PlaylistTrack(playlist_id=playlist.id, track_id=t2, position=6),
        ]
    )
    await db_session.flush()
    frozen_ts = datetime(2025, 1, 12, 0, 0, 0, tzinfo=UTC)
    pl_row = await _get_playlist_fresh(db_session, playlist.id)
    pl_row.updated_at = frozen_ts
    await db_session.commit()

    # Schema-level duplicate rejection.
    with pytest.raises(ValidationError, match="duplicate track UUIDs"):
        PlaylistReorderRequest(track_ids=[t1, t1])

    # Defensive service-level duplicate rejection even when schema validation is bypassed.
    with pytest.raises(AppError) as dup_err:
        await service.reorder_playlist_tracks(
            playlist_id=playlist.id,
            actor_id=owner_id,
            request=PlaylistReorderRequest.model_construct(track_ids=[t1, t1]),
        )
    assert dup_err.value.status_code == 422
    assert dup_err.value.code == "validation_error"
    await _assert_playlist_unlocked(db_engine, playlist.id)

    # Exact-set mismatch cases: missing, extra, unknown, hidden included, hidden substituted, empty.
    invalid_payloads = [
        [t1],
        [t1, t2, t3],
        [t1, t2, uuid.uuid4()],
        [t1, t_archived, t2],
        [t1, t_archived],
        [t1, t_draft],
        [],
    ]
    for bad_ids in invalid_payloads:
        with pytest.raises(AppError) as mismatch_err:
            await service.reorder_playlist_tracks(
                playlist_id=playlist.id,
                actor_id=owner_id,
                request=PlaylistReorderRequest(track_ids=bad_ids),
            )
        assert mismatch_err.value.status_code == 409
        assert mismatch_err.value.code == "playlist_tracks_mismatch"
        assert (
            mismatch_err.value.message == "Submitted track_ids do not match current playlist tracks"
        )
        await _assert_playlist_unlocked(db_engine, playlist.id)

    assert await _get_track_positions(db_session, playlist.id) == [
        (t1, 1),
        (t_archived, 3),
        (t2, 6),
    ]
    refreshed = await _get_playlist_fresh(db_session, playlist.id)
    assert refreshed.updated_at == frozen_ts


async def test_reorder_authorization_precedes_membership_and_catalog_reads(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "authz-reorder-owner")
    visitor = await _create_user(db_session, "authz-reorder-visitor")
    owner_id = owner.id
    visitor_id = visitor.id

    setup_service = _build_service(db_session)
    pub = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Public Order", visibility="public"),
    )
    priv = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Private Order", visibility="private"),
    )
    t1, t2 = _id("track:1"), _id("track:2")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=pub.id, track_id=t1, position=0),
            PlaylistTrack(playlist_id=pub.id, track_id=t2, position=1),
            PlaylistTrack(playlist_id=priv.id, track_id=t1, position=0),
        ]
    )
    await db_session.flush()
    frozen_ts = datetime(2025, 1, 13, 0, 0, 0, tzinfo=UTC)
    for pid in (pub.id, priv.id):
        row = await _get_playlist_fresh(db_session, pid)
        row.updated_at = frozen_ts
    await db_session.commit()

    class _SpyCatalog(CatalogRepository):
        def __init__(self, session: AsyncSession) -> None:
            super().__init__(session)
            self.calls: list[uuid.UUID] = []

        async def get_published_track(self, track_id: uuid.UUID) -> Track | None:
            self.calls.append(track_id)
            return await super().get_published_track(track_id)

    class _SpyPlaylists(PlaylistsRepository):
        def __init__(self, session: AsyncSession) -> None:
            super().__init__(session)
            self.membership_reads: int = 0

        async def list_playlist_tracks_for_reorder(
            self,
            playlist_id: uuid.UUID,
        ) -> list[tuple[uuid.UUID, int, str]]:
            self.membership_reads += 1
            return await super().list_playlist_tracks_for_reorder(playlist_id)

    spy_catalog = _SpyCatalog(db_session)
    spy_playlists = _SpyPlaylists(db_session)
    service = _build_service(db_session, playlists_repo=spy_playlists, catalog_repo=spy_catalog)

    with pytest.raises(AppError) as pub_err:
        await service.reorder_playlist_tracks(
            playlist_id=pub.id,
            actor_id=visitor_id,
            request=PlaylistReorderRequest(track_ids=[t2, t1]),
        )
    assert pub_err.value.status_code == 403
    assert pub_err.value.code == "playlist_forbidden"
    await _assert_playlist_unlocked(db_engine, pub.id)

    for target_id in (priv.id, uuid.uuid4()):
        with pytest.raises(AppError) as priv_err:
            await service.reorder_playlist_tracks(
                playlist_id=target_id,
                actor_id=visitor_id,
                request=PlaylistReorderRequest(track_ids=[]),
            )
        assert priv_err.value.status_code == 404
        assert priv_err.value.code == "playlist_not_found"
        assert priv_err.value.message == "Playlist not found"
    await _assert_playlist_unlocked(db_engine, priv.id)

    assert spy_playlists.membership_reads == 0
    assert spy_catalog.calls == []
    assert await _get_track_positions(db_session, pub.id) == [(t1, 0), (t2, 1)]
    assert await _get_track_positions(db_session, priv.id) == [(t1, 0)]
    assert (await _get_playlist_fresh(db_session, pub.id)).updated_at == frozen_ts
    assert (await _get_playlist_fresh(db_session, priv.id)).updated_at == frozen_ts


async def test_reorder_preserves_hidden_tracks_in_trailing_relative_order(
    db_session: AsyncSession,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "hidden-reorder-owner")
    service = _build_service(db_session)

    playlist = await service.create_playlist(
        owner_id=owner.id,
        request=PlaylistCreateRequest(name="Mixed Visibility", visibility="private"),
    )
    t1, t2, t3 = _id("track:1"), _id("track:2"), _id("track:3")
    t_archived = _id("track:9-archived")
    t_draft = _id("track:10-draft")

    # Interleaved sparse layout; hidden relative order is [archived@3, draft@8].
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=t1, position=0),
            PlaylistTrack(playlist_id=playlist.id, track_id=t_archived, position=3),
            PlaylistTrack(playlist_id=playlist.id, track_id=t2, position=5),
            PlaylistTrack(playlist_id=playlist.id, track_id=t_draft, position=8),
            PlaylistTrack(playlist_id=playlist.id, track_id=t3, position=12),
        ]
    )
    await db_session.commit()

    detail = await service.reorder_playlist_tracks(
        playlist_id=playlist.id,
        actor_id=owner.id,
        request=PlaylistReorderRequest(track_ids=[t3, t1, t2]),
    )
    assert detail.track_count == 3
    assert [(item.track.id, item.position) for item in detail.tracks] == [
        (t3, 0),
        (t1, 1),
        (t2, 2),
    ]
    assert await _get_track_positions(db_session, playlist.id) == [
        (t3, 0),
        (t1, 1),
        (t2, 2),
        (t_archived, 3),
        (t_draft, 4),
    ]

    # Second reorder confirms hidden order remains stable even when placed first in sparse setup.
    await db_session.execute(delete(PlaylistTrack).where(PlaylistTrack.playlist_id == playlist.id))
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=t_draft, position=1),
            PlaylistTrack(playlist_id=playlist.id, track_id=t_archived, position=4),
            PlaylistTrack(playlist_id=playlist.id, track_id=t1, position=9),
            PlaylistTrack(playlist_id=playlist.id, track_id=t2, position=20),
        ]
    )
    await db_session.commit()

    detail2 = await service.reorder_playlist_tracks(
        playlist_id=playlist.id,
        actor_id=owner.id,
        request=PlaylistReorderRequest(track_ids=[t2, t1]),
    )
    assert detail2.track_count == 2
    assert [(item.track.id, item.position) for item in detail2.tracks] == [(t2, 0), (t1, 1)]
    assert await _get_track_positions(db_session, playlist.id) == [
        (t2, 0),
        (t1, 1),
        (t_draft, 2),
        (t_archived, 3),
    ]


async def test_reorder_empty_and_hidden_only_playlists_are_noops(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "noop-reorder-owner")
    owner_id = owner.id

    class _NoWriteSpyRepo(PlaylistsRepository):
        def __init__(self, session: AsyncSession) -> None:
            super().__init__(session)
            self.write_calls = 0

        async def shift_playlist_track_positions(
            self,
            *,
            playlist_id: uuid.UUID,
            offset: int,
        ) -> int:
            self.write_calls += 1
            return await super().shift_playlist_track_positions(
                playlist_id=playlist_id,
                offset=offset,
            )

        async def assign_playlist_track_positions(
            self,
            *,
            playlist_id: uuid.UUID,
            target_positions: dict[uuid.UUID, int],
        ) -> int:
            self.write_calls += 1
            return await super().assign_playlist_track_positions(
                playlist_id=playlist_id,
                target_positions=target_positions,
            )

        async def touch_playlist_updated_at(self, playlist_id: uuid.UUID) -> None:
            self.write_calls += 1
            await super().touch_playlist_updated_at(playlist_id)

    spy_repo = _NoWriteSpyRepo(db_session)
    service = _build_service(db_session, playlists_repo=spy_repo)

    empty_pl = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Empty List", visibility="private"),
    )
    hidden_only_pl = await service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Hidden Only", visibility="private"),
    )
    t_archived = _id("track:9-archived")
    t_draft = _id("track:10-draft")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=hidden_only_pl.id, track_id=t_archived, position=5),
            PlaylistTrack(playlist_id=hidden_only_pl.id, track_id=t_draft, position=PG_INT4_MAX),
        ]
    )
    await db_session.flush()
    frozen_ts = datetime(2025, 1, 14, 0, 0, 0, tzinfo=UTC)
    for pid in (empty_pl.id, hidden_only_pl.id):
        row = await _get_playlist_fresh(db_session, pid)
        row.updated_at = frozen_ts
    await db_session.commit()

    # Empty playlist [] -> no writes, unchanged updated_at, unlocked.
    empty_detail = await service.reorder_playlist_tracks(
        playlist_id=empty_pl.id,
        actor_id=owner_id,
        request=PlaylistReorderRequest(track_ids=[]),
    )
    assert empty_detail.tracks == []
    assert empty_detail.track_count == 0
    assert empty_detail.updated_at == frozen_ts
    await _assert_playlist_unlocked(db_engine, empty_pl.id)

    # Hidden-only playlist [] -> no writes, hidden positions untouched (even PG_INT4_MAX), unlocked.
    hidden_detail = await service.reorder_playlist_tracks(
        playlist_id=hidden_only_pl.id,
        actor_id=owner_id,
        request=PlaylistReorderRequest(track_ids=[]),
    )
    assert hidden_detail.tracks == []
    assert hidden_detail.track_count == 0
    assert hidden_detail.updated_at == frozen_ts
    await _assert_playlist_unlocked(db_engine, hidden_only_pl.id)
    assert await _get_track_positions(db_session, hidden_only_pl.id) == [
        (t_archived, 5),
        (t_draft, PG_INT4_MAX),
    ]
    assert spy_repo.write_calls == 0

    # Submitting a non-empty list on an empty playlist still rejects with 409.
    with pytest.raises(AppError) as empty_mismatch:
        await service.reorder_playlist_tracks(
            playlist_id=empty_pl.id,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[_id("track:1")]),
        )
    assert empty_mismatch.value.status_code == 409
    assert empty_mismatch.value.code == "playlist_tracks_mismatch"
    await _assert_playlist_unlocked(db_engine, empty_pl.id)


async def test_reorder_safe_max_boundary_and_overflow_rejection(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "boundary-reorder-owner")
    owner_id = owner.id
    setup_service = _build_service(db_session)

    playlist = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Boundary", visibility="private"),
    )
    t1, t2 = _id("track:1"), _id("track:2")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=t1, position=0),
            PlaylistTrack(
                playlist_id=playlist.id,
                track_id=t2,
                position=MAX_SAFE_PLAYLIST_POSITION,
            ),
        ]
    )
    await db_session.commit()

    captured_phase1: list[tuple[uuid.UUID, int]] = []
    phase_calls: list[str] = []

    class _PhaseSpyRepo(PlaylistsRepository):
        async def shift_playlist_track_positions(
            self,
            *,
            playlist_id: uuid.UUID,
            offset: int,
        ) -> int:
            phase_calls.append(f"shift:{offset}")
            return await super().shift_playlist_track_positions(
                playlist_id=playlist_id,
                offset=offset,
            )

        async def assign_playlist_track_positions(
            self,
            *,
            playlist_id: uuid.UUID,
            target_positions: dict[uuid.UUID, int],
        ) -> int:
            phase_calls.append("assign")
            captured_phase1.extend(await _get_track_positions(self._session, playlist_id))
            return await super().assign_playlist_track_positions(
                playlist_id=playlist_id,
                target_positions=target_positions,
            )

    spy_repo = _PhaseSpyRepo(db_session)
    service = _build_service(db_session, playlists_repo=spy_repo)

    # max_pos == 1_073_741_823 succeeds: offset == 1_073_741_824, max temp == PG_INT4_MAX.
    detail = await service.reorder_playlist_tracks(
        playlist_id=playlist.id,
        actor_id=owner_id,
        request=PlaylistReorderRequest(track_ids=[t2, t1]),
    )
    expected_offset = MAX_SAFE_PLAYLIST_POSITION + 1
    assert phase_calls == [f"shift:{expected_offset}", "assign"]
    assert captured_phase1 == [
        (t1, expected_offset),
        (t2, PG_INT4_MAX),
    ]
    assert [(item.track.id, item.position) for item in detail.tracks] == [(t2, 0), (t1, 1)]
    assert await _get_track_positions(db_session, playlist.id) == [(t2, 0), (t1, 1)]

    # max_pos == 1_073_741_824 and PG_INT4_MAX both reject before any arithmetic/UPDATE.
    for unsafe_max in (MAX_SAFE_PLAYLIST_POSITION + 1, PG_INT4_MAX):
        phase_calls.clear()
        pt = await db_session.scalar(
            select(PlaylistTrack).where(
                PlaylistTrack.playlist_id == playlist.id,
                PlaylistTrack.track_id == t1,
            )
        )
        assert pt is not None
        pt.position = unsafe_max
        frozen_ts = datetime(2025, 1, 15, 0, 0, 0, tzinfo=UTC)
        pl_row = await _get_playlist_fresh(db_session, playlist.id)
        pl_row.updated_at = frozen_ts
        await db_session.commit()

        with pytest.raises(AppError) as overflow_err:
            await service.reorder_playlist_tracks(
                playlist_id=playlist.id,
                actor_id=owner_id,
                request=PlaylistReorderRequest(track_ids=[t1, t2]),
            )
        assert overflow_err.value.status_code == 409
        assert overflow_err.value.code == "playlist_position_space_exhausted"
        assert overflow_err.value.message == "Playlist position range exhausted"
        assert phase_calls == []
        await _assert_playlist_unlocked(db_engine, playlist.id)
        assert await _get_track_positions(db_session, playlist.id) == [
            (t2, 0),
            (t1, unsafe_max),
        ]
        assert (await _get_playlist_fresh(db_session, playlist.id)).updated_at == frozen_ts


async def test_reorder_mid_transaction_invariants_lock_and_full_rollback(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "rollback-reorder-owner")
    owner_id = owner.id
    setup_service = _build_service(db_session)

    playlist = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Rollback Check", visibility="private"),
    )
    t1, t2, t3 = _id("track:1"), _id("track:2"), _id("track:3")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=t1, position=0),
            PlaylistTrack(playlist_id=playlist.id, track_id=t2, position=2),
            PlaylistTrack(playlist_id=playlist.id, track_id=t3, position=5),
        ]
    )
    await db_session.flush()
    frozen_ts = datetime(2025, 1, 16, 0, 0, 0, tzinfo=UTC)
    pl_row = await _get_playlist_fresh(db_session, playlist.id)
    pl_row.updated_at = frozen_ts
    await db_session.commit()

    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    mid_tx_positions: list[tuple[uuid.UUID, int]] = []
    external_visible_positions: list[tuple[uuid.UUID, int]] = []
    lock_sqlstate: str | None = None

    class _FailBetweenPhasesRepo(PlaylistsRepository):
        async def assign_playlist_track_positions(
            self,
            *,
            playlist_id: uuid.UUID,
            target_positions: dict[uuid.UUID, int],
        ) -> int:
            nonlocal lock_sqlstate
            mid_tx_positions.extend(await _get_track_positions(self._session, playlist_id))
            async with session_factory() as verifier_session:
                external_visible_positions.extend(
                    await _get_track_positions(verifier_session, playlist_id)
                )
                with pytest.raises(OperationalError) as lock_exc:
                    await verifier_session.scalar(
                        select(Playlist)
                        .where(Playlist.id == playlist_id)
                        .with_for_update(nowait=True)
                    )
                lock_sqlstate = getattr(lock_exc.value.orig, "sqlstate", None)
                await verifier_session.rollback()
            raise RuntimeError("simulated failure between phase 1 and phase 2")

    failing_service = _build_service(
        db_session,
        playlists_repo=_FailBetweenPhasesRepo(db_session),
    )

    with pytest.raises(RuntimeError, match="simulated failure between phase 1 and phase 2"):
        await failing_service.reorder_playlist_tracks(
            playlist_id=playlist.id,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t3, t1, t2]),
        )

    # Phase 1 shifted all rows by offset=6 (strictly > old max 5, >= 0, unique).
    assert mid_tx_positions == [(t1, 6), (t2, 8), (t3, 11)]
    # READ COMMITTED independent session did not see temporary offset and hit FOR UPDATE lock.
    assert external_visible_positions == [(t1, 0), (t2, 2), (t3, 5)]
    assert lock_sqlstate == "55P03"

    # Full rollback released the lock and restored exact original positions & updated_at.
    await _assert_playlist_unlocked(db_engine, playlist.id)
    async with session_factory() as verifier_session:
        assert await _get_track_positions(verifier_session, playlist.id) == [
            (t1, 0),
            (t2, 2),
            (t3, 5),
        ]
        assert (await _get_playlist_fresh(verifier_session, playlist.id)).updated_at == frozen_ts


async def test_reorder_concurrent_hard_delete_before_phase1_rolls_back_409(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "hard-del-p1-owner")
    owner_id = owner.id
    setup_service = _build_service(db_session)

    playlist = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Hard Delete P1", visibility="private"),
    )
    solo_pl = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Hard Delete Solo", visibility="private"),
    )
    t1, t2, t3 = _id("track:1"), _id("track:2"), _id("track:3")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=t1, position=0),
            PlaylistTrack(playlist_id=playlist.id, track_id=t2, position=4),
            PlaylistTrack(playlist_id=solo_pl.id, track_id=t3, position=2),
        ]
    )
    await db_session.flush()
    frozen_ts = datetime(2025, 1, 17, 0, 0, 0, tzinfo=UTC)
    for pid in (playlist.id, solo_pl.id):
        row = await _get_playlist_fresh(db_session, pid)
        row.updated_at = frozen_ts
    await db_session.commit()

    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    # Case A: deleting one of multiple tracks between load and Phase 1 triggers rowcount mismatch.
    class _DeleteBeforeShiftRepo(PlaylistsRepository):
        async def get_max_track_position(self, playlist_id: uuid.UUID) -> int | None:
            async with session_factory() as deleter_session:
                await deleter_session.execute(delete(Track).where(Track.id == t2))
                await deleter_session.commit()
            return await super().get_max_track_position(playlist_id)

    race_service = _build_service(db_session, playlists_repo=_DeleteBeforeShiftRepo(db_session))
    with pytest.raises(AppError) as changed_err:
        await race_service.reorder_playlist_tracks(
            playlist_id=playlist.id,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t2, t1]),
        )
    assert changed_err.value.status_code == 409
    assert changed_err.value.code == "playlist_tracks_changed"
    assert changed_err.value.message == "Playlist membership changed while reordering; please retry"
    await _assert_playlist_unlocked(db_engine, playlist.id)
    assert await _get_track_positions(db_session, playlist.id) == [(t1, 0)]
    assert (await _get_playlist_fresh(db_session, playlist.id)).updated_at == frozen_ts

    # Case B: deleting the only track before MAX(position) returns None -> 409 rollback.
    class _DeleteSoloBeforeMaxRepo(PlaylistsRepository):
        async def get_max_track_position(self, playlist_id: uuid.UUID) -> int | None:
            async with session_factory() as deleter_session:
                await deleter_session.execute(delete(Track).where(Track.id == t3))
                await deleter_session.commit()
            return await super().get_max_track_position(playlist_id)

    solo_race_service = _build_service(
        db_session,
        playlists_repo=_DeleteSoloBeforeMaxRepo(db_session),
    )
    with pytest.raises(AppError) as solo_err:
        await solo_race_service.reorder_playlist_tracks(
            playlist_id=solo_pl.id,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t3]),
        )
    assert solo_err.value.status_code == 409
    assert solo_err.value.code == "playlist_tracks_changed"
    await _assert_playlist_unlocked(db_engine, solo_pl.id)
    assert await _get_track_positions(db_session, solo_pl.id) == []
    assert (await _get_playlist_fresh(db_session, solo_pl.id)).updated_at == frozen_ts


async def test_reorder_phase2_rowcount_mismatch_rolls_back_all_positions_409(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "p2-mismatch-owner")
    owner_id = owner.id
    setup_service = _build_service(db_session)

    playlist = await setup_service.create_playlist(
        owner_id=owner_id,
        request=PlaylistCreateRequest(name="Phase 2 Mismatch", visibility="private"),
    )
    t1, t2, t3 = _id("track:1"), _id("track:2"), _id("track:3")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=t1, position=0),
            PlaylistTrack(playlist_id=playlist.id, track_id=t2, position=2),
            PlaylistTrack(playlist_id=playlist.id, track_id=t3, position=5),
        ]
    )
    await db_session.flush()
    frozen_ts = datetime(2025, 1, 18, 0, 0, 0, tzinfo=UTC)
    pl_row = await _get_playlist_fresh(db_session, playlist.id)
    pl_row.updated_at = frozen_ts
    await db_session.commit()

    phase1_seen: list[tuple[uuid.UUID, int]] = []

    class _DropOneRowInPhase2Repo(PlaylistsRepository):
        async def assign_playlist_track_positions(
            self,
            *,
            playlist_id: uuid.UUID,
            target_positions: dict[uuid.UUID, int],
        ) -> int:
            # Verify Phase 1 shifted all 3 rows, then delete 1 row inside the same tx so
            # PostgreSQL's real Phase 2 CASE UPDATE returns rowcount=2 < len(target_positions)=3.
            phase1_seen.extend(await _get_track_positions(self._session, playlist_id))
            await self._session.execute(
                delete(PlaylistTrack).where(
                    PlaylistTrack.playlist_id == playlist_id,
                    PlaylistTrack.track_id == t2,
                )
            )
            return await super().assign_playlist_track_positions(
                playlist_id=playlist_id,
                target_positions=target_positions,
            )

    service = _build_service(db_session, playlists_repo=_DropOneRowInPhase2Repo(db_session))
    with pytest.raises(AppError) as changed_err:
        await service.reorder_playlist_tracks(
            playlist_id=playlist.id,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t3, t2, t1]),
        )
    assert changed_err.value.status_code == 409
    assert changed_err.value.code == "playlist_tracks_changed"
    assert changed_err.value.message == "Playlist membership changed while reordering; please retry"
    assert phase1_seen == [(t1, 6), (t2, 8), (t3, 11)]

    await _assert_playlist_unlocked(db_engine, playlist.id)
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as verifier_session:
        assert await _get_track_positions(verifier_session, playlist.id) == [
            (t1, 0),
            (t2, 2),
            (t3, 5),
        ]
        assert (await _get_playlist_fresh(verifier_session, playlist.id)).updated_at == frozen_ts


async def test_reorder_autobegun_session_and_lock_acquisition_lifecycle(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "autobegin-reorder")
    owner_id = owner.id
    raw_token = generate_session_token()
    now = datetime.now(UTC)
    db_session.add(
        Session(
            user_id=owner_id,
            token_hash=hash_session_token(raw_token),
            created_at=now,
            expires_at=now + timedelta(hours=24),
            last_seen_at=now,
            revoked_at=None,
        )
    )
    playlist = Playlist(owner_id=owner_id, name="Autobegin Order", visibility="private")
    db_session.add(playlist)
    await db_session.flush()
    t1, t2 = _id("track:1"), _id("track:2")
    db_session.add_all(
        [
            PlaylistTrack(playlist_id=playlist.id, track_id=t1, position=0),
            PlaylistTrack(playlist_id=playlist.id, track_id=t2, position=1),
        ]
    )
    await db_session.commit()

    auth_service = AuthService(
        repo=AuthRepository(db_session),
        db_session=db_session,
        password_service=Argon2PasswordService(
            time_cost=2,
            memory_cost=19456,
            parallelism=1,
            max_concurrency=2,
            acquire_timeout_seconds=2.0,
            execution_timeout_seconds=5.0,
        ),
        settings=Settings(app_env="test"),
    )
    resolved = await auth_service.resolve_session(raw_token)
    assert resolved is not None
    assert db_session.in_transaction() is True
    playlist_id = playlist.id
    actor_id = resolved.user.id

    # Deterministic Event-based pause verifies row lock is held during reorder and released after.
    locked_event = asyncio.Event()
    release_event = asyncio.Event()
    call_order: list[str] = []

    class _PausingRepo(PlaylistsRepository):
        async def lock_playlist(self, target_playlist_id: uuid.UUID) -> Playlist | None:
            call_order.append("lock_playlist")
            return await super().lock_playlist(target_playlist_id)

        async def list_playlist_tracks_for_reorder(
            self,
            target_playlist_id: uuid.UUID,
        ) -> list[tuple[uuid.UUID, int, str]]:
            call_order.append("list_playlist_tracks_for_reorder")
            locked_event.set()
            await release_event.wait()
            return await super().list_playlist_tracks_for_reorder(target_playlist_id)

    service = _build_service(db_session, playlists_repo=_PausingRepo(db_session))
    reorder_task = asyncio.create_task(
        service.reorder_playlist_tracks(
            playlist_id=playlist_id,
            actor_id=actor_id,
            request=PlaylistReorderRequest(track_ids=[t2, t1]),
        )
    )
    await locked_event.wait()

    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with session_factory() as probe_session:
        with pytest.raises(OperationalError) as lock_exc:
            await probe_session.scalar(
                select(Playlist).where(Playlist.id == playlist_id).with_for_update(nowait=True)
            )
        assert getattr(lock_exc.value.orig, "sqlstate", None) == "55P03"
        await probe_session.rollback()

    release_event.set()
    detail = await reorder_task
    assert call_order == ["lock_playlist", "list_playlist_tracks_for_reorder"]
    assert [(item.track.id, item.position) for item in detail.tracks] == [(t2, 0), (t1, 1)]
    await _assert_playlist_unlocked(db_engine, playlist_id)

    # Mismatch on an autobegun session also rolls back cleanly and releases lock.
    assert await auth_service.resolve_session(raw_token) is not None
    assert db_session.in_transaction() is True
    with pytest.raises(AppError) as err:
        await service.reorder_playlist_tracks(
            playlist_id=playlist_id,
            actor_id=actor_id,
            request=PlaylistReorderRequest(track_ids=[t1]),
        )
    assert err.value.status_code == 409
    assert err.value.code == "playlist_tracks_mismatch"
    await _assert_playlist_unlocked(db_engine, playlist_id)


async def _wait_for_lock_block(
    observer_session: AsyncSession,
    *,
    blocker_pid: int,
    waiter_pid: int,
    waiter_task: asyncio.Task[object],
) -> None:
    """Poll pg_stat_activity without sleeping until blocker_pid blocks waiter_pid on a lock."""
    stmt = text(
        """
        SELECT 1
        FROM pg_stat_activity
        WHERE pid = :waiter_pid
          AND wait_event_type = 'Lock'
          AND :blocker_pid = ANY(pg_blocking_pids(:waiter_pid))
        """
    )
    deadline = asyncio.get_running_loop().time() + 5.0
    while asyncio.get_running_loop().time() < deadline:
        if waiter_task.done():
            waiter_task.result()
            raise AssertionError(
                f"Waiter backend pid {waiter_pid} completed before blocking on pid {blocker_pid}"
            )
        blocked = await observer_session.scalar(
            stmt,
            {"waiter_pid": waiter_pid, "blocker_pid": blocker_pid},
        )
        if blocked == 1:
            return
    raise AssertionError(
        f"Timed out waiting for PostgreSQL backend pid {waiter_pid} "
        f"to block on lock held by pid {blocker_pid}"
    )


class _SpyWritePlaylistsRepo(PlaylistsRepository):
    """Test repository that optionally pauses after lock_playlist and counts write calls."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        locked_event: asyncio.Event | None = None,
        release_event: asyncio.Event | None = None,
    ) -> None:
        super().__init__(session)
        self._locked_event = locked_event
        self._release_event = release_event
        self.shift_calls = 0
        self.assign_calls = 0
        self.touch_calls = 0

    async def lock_playlist(self, playlist_id: uuid.UUID) -> Playlist | None:
        locked = await super().lock_playlist(playlist_id)
        if self._locked_event is not None and self._release_event is not None:
            self._locked_event.set()
            await asyncio.wait_for(self._release_event.wait(), timeout=5.0)
        return locked

    async def shift_playlist_track_positions(
        self,
        *,
        playlist_id: uuid.UUID,
        offset: int,
    ) -> int:
        self.shift_calls += 1
        return await super().shift_playlist_track_positions(
            playlist_id=playlist_id,
            offset=offset,
        )

    async def assign_playlist_track_positions(
        self,
        *,
        playlist_id: uuid.UUID,
        target_positions: dict[uuid.UUID, int],
    ) -> int:
        self.assign_calls += 1
        return await super().assign_playlist_track_positions(
            playlist_id=playlist_id,
            target_positions=target_positions,
        )

    async def touch_playlist_updated_at(self, playlist_id: uuid.UUID) -> None:
        self.touch_calls += 1
        await super().touch_playlist_updated_at(playlist_id)


async def _run_serialized_lock_interleaving[T1, T2](
    session_factory: async_sessionmaker[AsyncSession],
    *,
    worker1_action: Callable[[PlaylistsService], Awaitable[T1]],
    worker2_action: Callable[[PlaylistsService], Awaitable[T2]],
) -> tuple[T1, T2 | None, AppError | None, _SpyWritePlaylistsRepo]:
    """Run two distinct-session workers, proving PostgreSQL blocks worker 2 on worker 1's lock."""
    w1_locked = asyncio.Event()
    w1_release = asyncio.Event()
    w1_pid_holder: list[int] = []
    w2_pid_ready = asyncio.Event()
    w2_pid_holder: list[int] = []
    w2_repo_holder: list[_SpyWritePlaylistsRepo] = []

    async def _worker1() -> T1:
        async with session_factory() as w1_session:
            pid = int((await w1_session.execute(text("SELECT pg_backend_pid()"))).scalar_one())
            w1_pid_holder.append(pid)
            w1_repo = _SpyWritePlaylistsRepo(
                w1_session,
                locked_event=w1_locked,
                release_event=w1_release,
            )
            w1_service = _build_service(w1_session, playlists_repo=w1_repo)
            return await worker1_action(w1_service)

    async def _worker2() -> tuple[T2 | None, AppError | None]:
        async with session_factory() as w2_session:
            pid = int((await w2_session.execute(text("SELECT pg_backend_pid()"))).scalar_one())
            w2_pid_holder.append(pid)
            w2_repo = _SpyWritePlaylistsRepo(w2_session)
            w2_repo_holder.append(w2_repo)
            w2_service = _build_service(w2_session, playlists_repo=w2_repo)
            w2_pid_ready.set()
            try:
                return await worker2_action(w2_service), None
            except AppError as exc:
                return None, exc

    w1_task: asyncio.Task[T1] | None = None
    w2_task: asyncio.Task[tuple[T2 | None, AppError | None]] | None = None
    try:
        w1_task = asyncio.create_task(_worker1())
        await asyncio.wait_for(w1_locked.wait(), timeout=5.0)

        w2_task = asyncio.create_task(_worker2())
        await asyncio.wait_for(w2_pid_ready.wait(), timeout=5.0)

        w1_pid = w1_pid_holder[0]
        w2_pid = w2_pid_holder[0]
        assert w1_pid != w2_pid

        async with session_factory() as observer_session:
            try:
                await _wait_for_lock_block(
                    observer_session,
                    blocker_pid=w1_pid,
                    waiter_pid=w2_pid,
                    waiter_task=w2_task,
                )
            finally:
                await observer_session.rollback()

        assert not w2_task.done()
        w1_release.set()

        w1_result = await asyncio.wait_for(w1_task, timeout=5.0)
        w2_value, w2_err = await asyncio.wait_for(w2_task, timeout=5.0)
        return w1_result, w2_value, w2_err, w2_repo_holder[0]
    finally:
        w1_release.set()
        pending = [task for task in (w1_task, w2_task) if task is not None and not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait_for(
                asyncio.gather(*pending, return_exceptions=True),
                timeout=5.0,
            )


async def test_reorder_concurrent_sessions_serialize_without_deadlock(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    owner = await _create_user(db_session, "concurrent-reorder-owner")
    owner_id = owner.id
    t1, t2, t3, t4 = _id("track:1"), _id("track:2"), _id("track:3"), _id("track:4")
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    earlier = datetime(2025, 1, 19, 0, 0, 0, tzinfo=UTC)

    async def _seed_playlist(name: str, tracks: list[uuid.UUID]) -> uuid.UUID:
        pl = Playlist(
            owner_id=owner_id,
            name=name,
            visibility="private",
            created_at=earlier,
            updated_at=earlier,
        )
        db_session.add(pl)
        await db_session.flush()
        db_session.add_all(
            [
                PlaylistTrack(playlist_id=pl.id, track_id=tid, position=idx, added_by=owner_id)
                for idx, tid in enumerate(tracks)
            ]
        )
        await db_session.commit()
        return pl.id

    # 1. reorder (w1) blocks reorder (w2): last committed reorder wins with dense positions.
    pl_reorder_reorder = await _seed_playlist("Reorder Then Reorder", [t1, t2, t3])
    w1_rr, w2_rr, w2_rr_err, _ = await _run_serialized_lock_interleaving(
        session_factory,
        worker1_action=lambda svc: svc.reorder_playlist_tracks(
            playlist_id=pl_reorder_reorder,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t3, t2, t1]),
        ),
        worker2_action=lambda svc: svc.reorder_playlist_tracks(
            playlist_id=pl_reorder_reorder,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t2, t3, t1]),
        ),
    )
    assert w2_rr_err is None
    assert w2_rr is not None
    assert [(item.track.id, item.position) for item in w1_rr.tracks] == [
        (t3, 0),
        (t2, 1),
        (t1, 2),
    ]
    assert [(item.track.id, item.position) for item in w2_rr.tracks] == [
        (t2, 0),
        (t3, 1),
        (t1, 2),
    ]
    assert w1_rr.updated_at > earlier
    assert w2_rr.updated_at >= w1_rr.updated_at
    async with session_factory() as verifier:
        assert await _get_track_positions(verifier, pl_reorder_reorder) == [
            (t2, 0),
            (t3, 1),
            (t1, 2),
        ]
        assert (await _get_playlist_fresh(verifier, pl_reorder_reorder)).updated_at == (
            w2_rr.updated_at
        )
    await _assert_playlist_unlocked(db_engine, pl_reorder_reorder)

    # 2. reorder (w1) blocks add_track (w2): reordered tracks keep 0..2 and t4 appends at 3.
    pl_reorder_add = await _seed_playlist("Reorder Then Add", [t1, t2, t3])
    w1_ra, w2_ra, w2_ra_err, _ = await _run_serialized_lock_interleaving(
        session_factory,
        worker1_action=lambda svc: svc.reorder_playlist_tracks(
            playlist_id=pl_reorder_add,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t3, t1, t2]),
        ),
        worker2_action=lambda svc: svc.add_track_to_playlist(
            playlist_id=pl_reorder_add,
            actor_id=owner_id,
            track_id=t4,
        ),
    )
    assert w2_ra_err is None
    assert w2_ra is not None
    assert [(item.track.id, item.position) for item in w1_ra.tracks] == [
        (t3, 0),
        (t1, 1),
        (t2, 2),
    ]
    assert w2_ra.track.id == t4
    assert w2_ra.position == 3
    assert w1_ra.updated_at > earlier
    async with session_factory() as verifier:
        assert await _get_track_positions(verifier, pl_reorder_add) == [
            (t3, 0),
            (t1, 1),
            (t2, 2),
            (t4, 3),
        ]
        assert (await _get_playlist_fresh(verifier, pl_reorder_add)).updated_at >= w1_ra.updated_at
    await _assert_playlist_unlocked(db_engine, pl_reorder_add)

    # 3. add_track (w1) blocks stale reorder (w2): waiting reorder raises 409 mismatch.
    pl_add_reorder = await _seed_playlist("Add Then Stale Reorder", [t1, t2, t3])
    w1_ar, w2_ar, w2_ar_err, w2_ar_spy = await _run_serialized_lock_interleaving(
        session_factory,
        worker1_action=lambda svc: svc.add_track_to_playlist(
            playlist_id=pl_add_reorder,
            actor_id=owner_id,
            track_id=t4,
        ),
        worker2_action=lambda svc: svc.reorder_playlist_tracks(
            playlist_id=pl_add_reorder,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t3, t1, t2]),
        ),
    )
    assert w1_ar.track.id == t4
    assert w1_ar.position == 3
    assert w2_ar is None
    assert w2_ar_err is not None
    assert w2_ar_err.status_code == 409
    assert w2_ar_err.code == "playlist_tracks_mismatch"
    assert w2_ar_err.message == "Submitted track_ids do not match current playlist tracks"
    assert w2_ar_spy.shift_calls == 0
    assert w2_ar_spy.assign_calls == 0
    assert w2_ar_spy.touch_calls == 0
    async with session_factory() as verifier:
        assert await _get_track_positions(verifier, pl_add_reorder) == [
            (t1, 0),
            (t2, 1),
            (t3, 2),
            (t4, 3),
        ]
        assert (await _get_playlist_fresh(verifier, pl_add_reorder)).updated_at > earlier
    await _assert_playlist_unlocked(db_engine, pl_add_reorder)

    # 4. reorder (w1) blocks remove_track (w2): removing trailing t2 leaves exact dense 0..2.
    pl_reorder_rem = await _seed_playlist("Reorder Then Remove", [t1, t2, t3, t4])
    w1_rd, _, w2_rd_err, _ = await _run_serialized_lock_interleaving(
        session_factory,
        worker1_action=lambda svc: svc.reorder_playlist_tracks(
            playlist_id=pl_reorder_rem,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t4, t1, t3, t2]),
        ),
        worker2_action=lambda svc: svc.remove_track_from_playlist(
            playlist_id=pl_reorder_rem,
            actor_id=owner_id,
            track_id=t2,
        ),
    )
    assert w2_rd_err is None
    assert [(item.track.id, item.position) for item in w1_rd.tracks] == [
        (t4, 0),
        (t1, 1),
        (t3, 2),
        (t2, 3),
    ]
    assert w1_rd.updated_at > earlier
    async with session_factory() as verifier:
        assert await _get_track_positions(verifier, pl_reorder_rem) == [
            (t4, 0),
            (t1, 1),
            (t3, 2),
        ]
        assert (await _get_playlist_fresh(verifier, pl_reorder_rem)).updated_at >= w1_rd.updated_at
    await _assert_playlist_unlocked(db_engine, pl_reorder_rem)

    # 5. remove_track (w1) blocks stale reorder (w2): waiting reorder raises 409 mismatch.
    pl_rem_reorder = await _seed_playlist("Remove Then Stale Reorder", [t1, t2, t3, t4])
    _, w2_dr, w2_dr_err, w2_dr_spy = await _run_serialized_lock_interleaving(
        session_factory,
        worker1_action=lambda svc: svc.remove_track_from_playlist(
            playlist_id=pl_rem_reorder,
            actor_id=owner_id,
            track_id=t2,
        ),
        worker2_action=lambda svc: svc.reorder_playlist_tracks(
            playlist_id=pl_rem_reorder,
            actor_id=owner_id,
            request=PlaylistReorderRequest(track_ids=[t4, t3, t2, t1]),
        ),
    )
    assert w2_dr is None
    assert w2_dr_err is not None
    assert w2_dr_err.status_code == 409
    assert w2_dr_err.code == "playlist_tracks_mismatch"
    assert w2_dr_err.message == "Submitted track_ids do not match current playlist tracks"
    assert w2_dr_spy.shift_calls == 0
    assert w2_dr_spy.assign_calls == 0
    assert w2_dr_spy.touch_calls == 0
    async with session_factory() as verifier:
        assert await _get_track_positions(verifier, pl_rem_reorder) == [
            (t1, 0),
            (t3, 2),
            (t4, 3),
        ]
        assert (await _get_playlist_fresh(verifier, pl_rem_reorder)).updated_at > earlier
    await _assert_playlist_unlocked(db_engine, pl_rem_reorder)
