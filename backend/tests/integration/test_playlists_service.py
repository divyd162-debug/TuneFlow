import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import Argon2PasswordService, generate_session_token, hash_session_token
from app.models.playlist import Playlist, PlaylistTrack
from app.models.session import Session
from app.models.user import User
from app.modules.auth.repository import AuthRepository
from app.modules.auth.service import AuthService
from app.modules.playlists.repository import PlaylistsRepository
from app.modules.playlists.schemas import PlaylistCreateRequest, PlaylistUpdateRequest
from app.modules.playlists.service import PlaylistsService
from scripts.seed import _id, seed_catalog


def _build_service(
    db_session: AsyncSession,
    *,
    settings: Settings | None = None,
) -> PlaylistsService:
    effective_settings = settings or Settings(app_env="test")
    return PlaylistsService(
        db_session=db_session,
        playlists_repo=PlaylistsRepository(db_session),
        settings=effective_settings,
    )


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
