import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import Argon2PasswordService, generate_session_token, hash_session_token
from app.models.catalog import Album, Track
from app.models.playback import PlayEvent
from app.models.session import Session
from app.models.user import User
from app.modules.auth.repository import AuthRepository
from app.modules.auth.service import AuthService
from app.modules.catalog.repository import CatalogRepository
from app.modules.media.interface import MediaObjectInfo
from app.modules.playback.repository import PlaybackRepository
from app.modules.playback.schemas import (
    PlayEventCreateRequest,
    PlayEventRecordResponse,
    PlayEventSource,
)
from app.modules.playback.service import (
    PlaybackService,
    compute_meaningful_play_threshold_ms,
)
from scripts.seed import _id, seed_catalog


class _UnusedStorage:
    """Typed MediaStorage stub for play-event service tests that never invoke URL signing."""

    def create_read_url(self, object_key: str, expires_in_seconds: int) -> tuple[str, datetime]:
        raise AssertionError("create_read_url should not be called in play-event tests")

    async def head_object(self, object_key: str) -> MediaObjectInfo | None:
        raise AssertionError("head_object should not be called in play-event tests")

    def open_range_stream(
        self,
        object_key: str,
        start: int,
        end: int,
        chunk_size: int = 65536,
    ) -> AsyncIterator[bytes]:
        raise AssertionError("open_range_stream should not be called in play-event tests")


class _StubCatalogMissingDuration(CatalogRepository):
    """Test double simulating a track row lacking duration_ms."""

    def __init__(self, session: AsyncSession, track: Track) -> None:
        super().__init__(session)
        self._track = track

    async def get_published_track(self, track_id: uuid.UUID) -> Track | None:
        if track_id == self._track.id:
            return self._track
        return None


class _HardDeleteBeforeInsertCatalogRepo(CatalogRepository):
    """Test double that hard-deletes the track in an independent session after lookup."""

    def __init__(self, session: AsyncSession, engine: AsyncEngine) -> None:
        super().__init__(session)
        self._engine = engine

    async def get_published_track(self, track_id: uuid.UUID) -> Track | None:
        track = await super().get_published_track(track_id)
        if track is not None:
            session_factory = async_sessionmaker(
                bind=self._engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            async with session_factory() as deleter:
                await deleter.execute(delete(Track).where(Track.id == track_id))
                await deleter.commit()
        return track


class _VanishedOnLookupPlaybackRepo(PlaybackRepository):
    """Test double simulating a row disappearing between ON CONFLICT DO NOTHING and SELECT."""

    async def get_play_event_by_idempotency_key(
        self,
        *,
        user_id: uuid.UUID,
        idempotency_key: str,
    ) -> PlayEvent | None:
        return None


class _HookedInsertPlaybackRepo(PlaybackRepository):
    """Repository wrapper that signals after insert and waits before releasing the transaction."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        inserted_event: asyncio.Event,
        release_event: asyncio.Event,
    ) -> None:
        super().__init__(session)
        self._inserted_event = inserted_event
        self._release_event = release_event

    async def insert_play_event_idempotent(
        self,
        *,
        user_id: uuid.UUID,
        track_id: uuid.UUID,
        idempotency_key: str,
        started_at: datetime,
        played_ms: int,
        source: str | None,
    ) -> PlayEvent | None:
        row = await super().insert_play_event_idempotent(
            user_id=user_id,
            track_id=track_id,
            idempotency_key=idempotency_key,
            started_at=started_at,
            played_ms=played_ms,
            source=source,
        )
        self._inserted_event.set()
        await asyncio.wait_for(self._release_event.wait(), timeout=5.0)
        return row


def _build_service(
    db_session: AsyncSession,
    *,
    catalog_repo: CatalogRepository | None = None,
    playback_repo: PlaybackRepository | None = None,
) -> PlaybackService:
    return PlaybackService(
        catalog_repo=catalog_repo or CatalogRepository(db_session),
        storage=_UnusedStorage(),
        url_ttl_seconds=600,
        db_session=db_session,
        playback_repo=playback_repo or PlaybackRepository(db_session),
    )


async def _create_user(db_session: AsyncSession, label: str = "listener") -> User:
    user = User(
        email=f"{label}-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="argon2-placeholder-hash",
        display_name=f"User {label}",
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


async def _create_track(
    db_session: AsyncSession,
    *,
    duration_ms: int | None = 180_000,
    status: str = "published",
    label: str = "track",
) -> Track:
    album = Album(title=f"Album {label}-{uuid.uuid4().hex[:6]}", album_type="album")
    db_session.add(album)
    await db_session.flush()

    track = Track(
        title=f"Track {label}",
        album_id=album.id,
        duration_ms=duration_ms,
        size_bytes=4_096_000 if status == "published" else None,
        audio_key=f"demo/{uuid.uuid4()}.mp3" if status == "published" else None,
        license_name="CC0" if status == "published" else None,
        license_url="https://creativecommons.org/publicdomain/zero/1.0/"
        if status == "published"
        else None,
        attribution="TuneFlow Demo Artist" if status == "published" else None,
        status=status,
    )
    db_session.add(track)
    await db_session.commit()
    await db_session.refresh(track)
    return track


def _make_request(
    track_id: uuid.UUID,
    *,
    idempotency_key: str | None = None,
    played_ms: int = 30_000,
    started_at: datetime | str | None = None,
    source: PlayEventSource | None = "player",
) -> PlayEventCreateRequest:
    return PlayEventCreateRequest(
        track_id=track_id,
        idempotency_key=idempotency_key or f"ev_{uuid.uuid4().hex[:16]}",
        played_ms=played_ms,
        started_at=started_at
        if started_at is not None
        else datetime.now(UTC) - timedelta(minutes=1),
        source=source,
    )


async def _count_events(db_session: AsyncSession) -> int:
    total = await db_session.scalar(select(func.count(PlayEvent.id)))
    return int(total or 0)


async def _wait_for_lock_block(
    observer_session: AsyncSession,
    *,
    blocker_pid: int,
    waiter_pid: int,
    waiter_task: asyncio.Task[object],
) -> None:
    """Poll pg_stat_activity without sleeping until blocker_pid blocks waiter_pid."""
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
        await asyncio.sleep(0)
    raise AssertionError(f"Timed out waiting for pid {waiter_pid} to block on pid {blocker_pid}")


async def _run_conflict_interleaving(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    worker1_action: Callable[
        [AsyncSession, asyncio.Event, asyncio.Event], Awaitable[PlayEvent | None]
    ],
    worker2_action: Callable[[AsyncSession], Awaitable[PlayEventRecordResponse]],
) -> tuple[PlayEvent | None, PlayEventRecordResponse | None, AppError | None]:
    """Run two sessions proving worker 2 blocks on PostgreSQL's unique index lock."""
    w1_inserted = asyncio.Event()
    w1_release = asyncio.Event()
    w1_pid_holder: list[int] = []
    w2_pid_holder: list[int] = []
    w2_ready = asyncio.Event()

    async def _worker1() -> PlayEvent | None:
        async with session_factory() as w1_session:
            pid = int((await w1_session.execute(text("SELECT pg_backend_pid()"))).scalar_one())
            w1_pid_holder.append(pid)
            return await worker1_action(w1_session, w1_inserted, w1_release)

    async def _worker2() -> tuple[PlayEventRecordResponse | None, AppError | None]:
        async with session_factory() as w2_session:
            pid = int((await w2_session.execute(text("SELECT pg_backend_pid()"))).scalar_one())
            w2_pid_holder.append(pid)
            w2_ready.set()
            try:
                return await worker2_action(w2_session), None
            except AppError as exc:
                return None, exc

    w1_task: asyncio.Task[PlayEvent | None] | None = None
    w2_task: asyncio.Task[tuple[PlayEventRecordResponse | None, AppError | None]] | None = None
    try:
        w1_task = asyncio.create_task(_worker1())
        await asyncio.wait_for(w1_inserted.wait(), timeout=5.0)

        w2_task = asyncio.create_task(_worker2())
        await asyncio.wait_for(w2_ready.wait(), timeout=5.0)

        assert w1_pid_holder[0] != w2_pid_holder[0]

        async with session_factory() as observer:
            try:
                await _wait_for_lock_block(
                    observer,
                    blocker_pid=w1_pid_holder[0],
                    waiter_pid=w2_pid_holder[0],
                    waiter_task=w2_task,
                )
            finally:
                await observer.rollback()

        assert not w2_task.done()
        w1_release.set()

        w1_result = await asyncio.wait_for(w1_task, timeout=5.0)
        w2_value, w2_err = await asyncio.wait_for(w2_task, timeout=5.0)
        return w1_result, w2_value, w2_err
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


# ---------------------------------------------------------------------------
# Repository persistence, conflict handling, and recovery
# ---------------------------------------------------------------------------


async def test_repository_insert_conflict_retrieve_and_transaction_recovery(
    db_session: AsyncSession,
) -> None:
    user_a = await _create_user(db_session, "repo-a")
    user_b = await _create_user(db_session, "repo-b")
    track = await _create_track(db_session, duration_ms=180_000, label="repo-track")
    repo = PlaybackRepository(db_session)
    started = datetime.now(UTC) - timedelta(minutes=2)
    shared_key = "shared_key-1234"

    inserted_a = await repo.insert_play_event_idempotent(
        user_id=user_a.id,
        track_id=track.id,
        idempotency_key=shared_key,
        started_at=started,
        played_ms=30_000,
        source="playlist",
    )
    assert inserted_a is not None
    assert inserted_a.id is not None
    assert inserted_a.user_id == user_a.id
    assert inserted_a.track_id == track.id
    assert inserted_a.idempotency_key == shared_key
    assert inserted_a.started_at.astimezone(UTC) == started
    assert inserted_a.played_ms == 30_000
    assert inserted_a.source == "playlist"
    assert inserted_a.created_at.tzinfo is not None
    await db_session.commit()

    # Duplicate key for the same user returns None without aborting the transaction.
    duplicate = await repo.insert_play_event_idempotent(
        user_id=user_a.id,
        track_id=track.id,
        idempotency_key=shared_key,
        started_at=started,
        played_ms=45_000,
        source="queue",
    )
    assert duplicate is None

    # Retrieval inside the same transaction works immediately after conflict handling.
    fetched_a = await repo.get_play_event_by_idempotency_key(
        user_id=user_a.id,
        idempotency_key=shared_key,
    )
    assert fetched_a is not None
    assert fetched_a.id == inserted_a.id
    assert fetched_a.played_ms == 30_000
    assert fetched_a.source == "playlist"

    # Retrieval is strictly scoped to (user_id, idempotency_key).
    assert (
        await repo.get_play_event_by_idempotency_key(
            user_id=user_b.id,
            idempotency_key=shared_key,
        )
        is None
    )
    assert (
        await repo.get_play_event_by_idempotency_key(
            user_id=user_a.id,
            idempotency_key="missing_key_9999",
        )
        is None
    )

    # Same transaction remains healthy and can immediately insert for user_b with the same key.
    inserted_b = await repo.insert_play_event_idempotent(
        user_id=user_b.id,
        track_id=track.id,
        idempotency_key=shared_key,
        started_at=started,
        played_ms=30_000,
        source=None,
    )
    assert inserted_b is not None
    assert inserted_b.id != inserted_a.id
    assert inserted_b.source is None
    await db_session.commit()

    assert await _count_events(db_session) == 2


async def test_repository_concurrent_duplicate_insertion_commit_and_rollback(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    user = await _create_user(db_session, "repo-conc")
    track = await _create_track(db_session, duration_ms=180_000, label="repo-conc-track")
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    started = datetime.now(UTC) - timedelta(minutes=2)
    commit_key = "conc_commit_1234"
    rollback_key = "conc_rollback_1234"

    # Case 1: worker 1 commits while worker 2 waits on unique index lock -> deduplicated.
    async def _w1_commit(
        s: AsyncSession,
        inserted_ev: asyncio.Event,
        release_ev: asyncio.Event,
    ) -> PlayEvent | None:
        repo = _HookedInsertPlaybackRepo(s, inserted_event=inserted_ev, release_event=release_ev)
        row = await repo.insert_play_event_idempotent(
            user_id=user.id,
            track_id=track.id,
            idempotency_key=commit_key,
            started_at=started,
            played_ms=30_000,
            source="home",
        )
        await s.commit()
        return row

    async def _w2_same(s: AsyncSession) -> PlayEventRecordResponse:
        return await _build_service(s).record_play_event(
            user_id=user.id,
            request=_make_request(
                track.id,
                idempotency_key=commit_key,
                played_ms=30_000,
                started_at=started,
                source="home",
            ),
        )

    w1_row, w2_resp, w2_err = await _run_conflict_interleaving(
        session_factory,
        worker1_action=_w1_commit,
        worker2_action=_w2_same,
    )
    assert w1_row is not None
    assert w2_err is None
    assert w2_resp is not None
    assert w2_resp.recorded is True
    assert w2_resp.reason == "deduplicated"
    assert w2_resp.event is not None
    assert w2_resp.event.id == w1_row.id

    # Case 2: worker 1 rolls back while worker 2 waits -> worker 2 inserts cleanly.
    async def _w1_rollback(
        s: AsyncSession,
        inserted_ev: asyncio.Event,
        release_ev: asyncio.Event,
    ) -> PlayEvent | None:
        repo = _HookedInsertPlaybackRepo(s, inserted_event=inserted_ev, release_event=release_ev)
        row = await repo.insert_play_event_idempotent(
            user_id=user.id,
            track_id=track.id,
            idempotency_key=rollback_key,
            started_at=started,
            played_ms=30_000,
            source="album",
        )
        await s.rollback()
        return row

    async def _w2_after_rollback(s: AsyncSession) -> PlayEventRecordResponse:
        return await _build_service(s).record_play_event(
            user_id=user.id,
            request=_make_request(
                track.id,
                idempotency_key=rollback_key,
                played_ms=30_000,
                started_at=started,
                source="album",
            ),
        )

    _, rb_resp, rb_err = await _run_conflict_interleaving(
        session_factory,
        worker1_action=_w1_rollback,
        worker2_action=_w2_after_rollback,
    )
    assert rb_err is None
    assert rb_resp is not None
    assert rb_resp.recorded is True
    assert rb_resp.reason == "recorded"
    assert rb_resp.event is not None

    # Case 3: worker 1 commits a different payload while worker 2 waits -> 409 conflict.
    mismatch_key = "conc_mismatch_1234"

    async def _w1_mismatch(
        s: AsyncSession,
        inserted_ev: asyncio.Event,
        release_ev: asyncio.Event,
    ) -> PlayEvent | None:
        repo = _HookedInsertPlaybackRepo(s, inserted_event=inserted_ev, release_event=release_ev)
        row = await repo.insert_play_event_idempotent(
            user_id=user.id,
            track_id=track.id,
            idempotency_key=mismatch_key,
            started_at=started,
            played_ms=30_000,
            source="home",
        )
        await s.commit()
        return row

    async def _w2_mismatch(s: AsyncSession) -> PlayEventRecordResponse:
        return await _build_service(s).record_play_event(
            user_id=user.id,
            request=_make_request(
                track.id,
                idempotency_key=mismatch_key,
                played_ms=31_000,
                started_at=started,
                source="home",
            ),
        )

    _, mm_resp, mm_err = await _run_conflict_interleaving(
        session_factory,
        worker1_action=_w1_mismatch,
        worker2_action=_w2_mismatch,
    )
    assert mm_resp is None
    assert mm_err is not None
    assert mm_err.status_code == 409
    assert mm_err.code == "idempotency_key_conflict"

    assert await _count_events(db_session) == 3


# ---------------------------------------------------------------------------
# Meaningful-play threshold formula
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("duration_ms", "expected_threshold_ms"),
    [
        (1, 1),
        (800, 800),
        (999, 999),
        (1_000, 1_000),
        (1_500, 1_000),
        (1_999, 1_000),
        (2_000, 1_000),
        (2_001, 1_000),
        (2_002, 1_001),
        (40_000, 20_000),
        (40_001, 20_000),
        (59_999, 29_999),
        (60_000, 30_000),
        (60_001, 30_000),
        (240_000, 30_000),
    ],
)
def test_compute_meaningful_play_threshold_ms_boundaries(
    duration_ms: int,
    expected_threshold_ms: int,
) -> None:
    assert compute_meaningful_play_threshold_ms(duration_ms) == expected_threshold_ms


@pytest.mark.parametrize("bad_duration", [0, -1, -60_000])
def test_compute_meaningful_play_threshold_ms_rejects_non_positive(bad_duration: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        compute_meaningful_play_threshold_ms(bad_duration)


# ---------------------------------------------------------------------------
# Track validation & duration sanity bounds
# ---------------------------------------------------------------------------


async def test_service_track_validation_and_duration_sanity_bounds(
    db_session: AsyncSession,
) -> None:
    user = await _create_user(db_session, "track-val")
    published_short = await _create_track(db_session, duration_ms=40_000, label="pub-short")
    published_long = await _create_track(db_session, duration_ms=120_000, label="pub-long")
    draft = await _create_track(db_session, duration_ms=120_000, status="draft", label="draft")
    archived = await _create_track(
        db_session, duration_ms=120_000, status="archived", label="archived"
    )
    service = _build_service(db_session)

    # Missing, draft, and archived tracks -> 404 track_not_found.
    for bad_track_id in (uuid.uuid4(), draft.id, archived.id):
        with pytest.raises(AppError) as exc_info:
            await service.record_play_event(
                user_id=user.id,
                request=_make_request(bad_track_id, played_ms=30_000),
            )
        assert exc_info.value.status_code == 404
        assert exc_info.value.code == "track_not_found"

    # Defensive invariant guard if a returned track unexpectedly lacks duration_ms.
    missing_duration = Track(id=uuid.uuid4(), title="Incomplete", duration_ms=None)
    stub_service = _build_service(
        db_session,
        catalog_repo=_StubCatalogMissingDuration(db_session, missing_duration),
    )
    with pytest.raises(AppError) as incomplete_exc:
        await stub_service.record_play_event(
            user_id=user.id,
            request=_make_request(missing_duration.id, played_ms=30_000),
        )
    assert incomplete_exc.value.status_code == 404
    assert incomplete_exc.value.code == "track_not_found"

    # Duration sanity limit accepted exactly at duration_ms * 2.
    short_boundary = await service.record_play_event(
        user_id=user.id,
        request=_make_request(published_short.id, played_ms=80_000),
    )
    assert short_boundary.recorded is True
    assert short_boundary.reason == "recorded"

    long_boundary = await service.record_play_event(
        user_id=user.id,
        request=_make_request(published_long.id, played_ms=240_000),
    )
    assert long_boundary.recorded is True
    assert long_boundary.reason == "recorded"

    # Immediately above duration_ms * 2 -> 422 validation_error.
    for track_id, over_limit in (
        (published_short.id, 80_001),
        (published_long.id, 240_001),
    ):
        with pytest.raises(AppError) as limit_exc:
            await service.record_play_event(
                user_id=user.id,
                request=_make_request(track_id, played_ms=over_limit),
            )
        assert limit_exc.value.status_code == 422
        assert limit_exc.value.code == "validation_error"

    # Direct negative value bypassing Pydantic validation is still rejected with 422.
    negative_req = PlayEventCreateRequest.model_construct(
        track_id=published_short.id,
        idempotency_key="neg_bypass_1234",
        played_ms=-1,
        started_at=datetime.now(UTC),
        source="player",
    )
    with pytest.raises(AppError) as neg_exc:
        await service.record_play_event(user_id=user.id, request=negative_req)
    assert neg_exc.value.status_code == 422
    assert neg_exc.value.code == "validation_error"

    assert await _count_events(db_session) == 2


# ---------------------------------------------------------------------------
# Service completion threshold enforcement
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("duration_ms", "below_ms", "exact_ms", "above_ms"),
    [
        (800, 799, 800, 801),
        (1_500, 999, 1_000, 1_001),
        (40_000, 19_999, 20_000, 20_001),
        (40_001, 19_999, 20_000, 20_001),
        (60_000, 29_999, 30_000, 30_001),
        (240_000, 29_999, 30_000, 30_001),
    ],
)
async def test_service_completion_threshold_boundaries(
    db_session: AsyncSession,
    duration_ms: int,
    below_ms: int,
    exact_ms: int,
    above_ms: int,
) -> None:
    user = await _create_user(db_session, f"thresh-{duration_ms}")
    track = await _create_track(db_session, duration_ms=duration_ms, label=f"t-{duration_ms}")
    service = _build_service(db_session)

    zero_resp = await service.record_play_event(
        user_id=user.id,
        request=_make_request(track.id, played_ms=0),
    )
    assert zero_resp == PlayEventRecordResponse(
        recorded=False,
        reason="below_threshold",
        event=None,
    )

    below_resp = await service.record_play_event(
        user_id=user.id,
        request=_make_request(track.id, played_ms=below_ms),
    )
    assert below_resp == PlayEventRecordResponse(
        recorded=False,
        reason="below_threshold",
        event=None,
    )
    assert await _count_events(db_session) == 0

    exact_resp = await service.record_play_event(
        user_id=user.id,
        request=_make_request(track.id, played_ms=exact_ms),
    )
    assert exact_resp.recorded is True
    assert exact_resp.reason == "recorded"
    assert exact_resp.event is not None
    assert exact_resp.event.played_ms == exact_ms

    above_resp = await service.record_play_event(
        user_id=user.id,
        request=_make_request(track.id, played_ms=above_ms),
    )
    assert above_resp.recorded is True
    assert above_resp.reason == "recorded"
    assert above_resp.event is not None
    assert above_resp.event.played_ms == above_ms

    assert await _count_events(db_session) == 2


# ---------------------------------------------------------------------------
# Service idempotency contract & canonical field comparisons
# ---------------------------------------------------------------------------


async def test_service_idempotency_canonical_comparison_and_timezone_normalization(
    db_session: AsyncSession,
) -> None:
    user_a = await _create_user(db_session, "idem-a")
    user_b = await _create_user(db_session, "idem-b")
    track_1 = await _create_track(db_session, duration_ms=180_000, label="idem-t1")
    track_2 = await _create_track(db_session, duration_ms=180_000, label="idem-t2")
    user_a_id, user_b_id = user_a.id, user_b.id
    track_1_id, track_2_id = track_1.id, track_2.id
    service = _build_service(db_session)

    base_started = (datetime.now(UTC) - timedelta(hours=1)).replace(microsecond=123_456)
    ist = timezone(timedelta(hours=5, minutes=30))
    edt = timezone(timedelta(hours=-4))
    key = "idem_canonical_01"

    first = await service.record_play_event(
        user_id=user_a_id,
        request=_make_request(
            track_1_id,
            idempotency_key=key,
            played_ms=30_000,
            started_at=base_started,
            source="playlist",
        ),
    )
    assert first.recorded is True
    assert first.reason == "recorded"
    assert first.event is not None
    assert db_session.in_transaction() is False

    # Exact retry returns deduplicated with identical event metadata and preserves ORM state.
    exact_retry = await service.record_play_event(
        user_id=user_a_id,
        request=_make_request(
            track_1_id,
            idempotency_key=key,
            played_ms=30_000,
            started_at=base_started,
            source="playlist",
        ),
    )
    assert exact_retry.recorded is True
    assert exact_retry.reason == "deduplicated"
    assert exact_retry.event == first.event
    assert db_session.in_transaction() is False
    # commit() honors expire_on_commit=False so attached objects remain readable.
    assert user_a.id == user_a_id

    # Equivalent timestamps with different timezone offsets normalize to equal UTC instants.
    for tz in (ist, edt):
        tz_retry = await service.record_play_event(
            user_id=user_a_id,
            request=_make_request(
                track_1_id,
                idempotency_key=key,
                played_ms=30_000,
                started_at=base_started.astimezone(tz).isoformat(),
                source="playlist",
            ),
        )
        assert tz_retry.reason == "deduplicated"
        assert tz_retry.event == first.event

    # Direct non-UTC aware datetime (bypassing schema normalization) also compares via UTC.
    non_utc_req = PlayEventCreateRequest.model_construct(
        track_id=track_1_id,
        idempotency_key=key,
        played_ms=30_000,
        started_at=base_started.astimezone(ist),
        source="playlist",
    )
    non_utc_retry = await service.record_play_event(user_id=user_a_id, request=non_utc_req)
    assert non_utc_retry.reason == "deduplicated"
    assert non_utc_retry.event == first.event

    # Any single canonical field mismatch -> 409 idempotency_key_conflict.
    mismatches = [
        _make_request(
            track_2_id,
            idempotency_key=key,
            played_ms=30_000,
            started_at=base_started,
            source="playlist",
        ),
        _make_request(
            track_1_id,
            idempotency_key=key,
            played_ms=30_001,
            started_at=base_started,
            source="playlist",
        ),
        _make_request(
            track_1_id,
            idempotency_key=key,
            played_ms=30_000,
            started_at=base_started + timedelta(microseconds=1),
            source="playlist",
        ),
        _make_request(
            track_1_id,
            idempotency_key=key,
            played_ms=30_000,
            started_at=base_started + timedelta(seconds=1),
            source="playlist",
        ),
        _make_request(
            track_1_id,
            idempotency_key=key,
            played_ms=30_000,
            started_at=base_started,
            source="queue",
        ),
        _make_request(
            track_1_id,
            idempotency_key=key,
            played_ms=30_000,
            started_at=base_started,
            source=None,
        ),
    ]
    for conflicting_req in mismatches:
        with pytest.raises(AppError) as conflict_exc:
            await service.record_play_event(user_id=user_a_id, request=conflicting_req)
        assert conflict_exc.value.status_code == 409
        assert conflict_exc.value.code == "idempotency_key_conflict"
        assert db_session.in_transaction() is False

    # Session remains usable after conflicts; null source compares equal to null and != non-null.
    null_key = "idem_null_src_01"
    null_first = await service.record_play_event(
        user_id=user_a_id,
        request=_make_request(
            track_1_id,
            idempotency_key=null_key,
            played_ms=30_000,
            started_at=base_started,
            source=None,
        ),
    )
    assert null_first.recorded is True
    assert null_first.reason == "recorded"
    assert null_first.event is not None
    assert null_first.event.source is None

    null_retry = await service.record_play_event(
        user_id=user_a_id,
        request=_make_request(
            track_1_id,
            idempotency_key=null_key,
            played_ms=30_000,
            started_at=base_started.astimezone(edt),
            source=None,
        ),
    )
    assert null_retry.reason == "deduplicated"
    assert null_retry.event == null_first.event

    with pytest.raises(AppError) as null_conflict:
        await service.record_play_event(
            user_id=user_a_id,
            request=_make_request(
                track_1_id,
                idempotency_key=null_key,
                played_ms=30_000,
                started_at=base_started,
                source="player",
            ),
        )
    assert null_conflict.value.status_code == 409
    assert null_conflict.value.code == "idempotency_key_conflict"

    # Same key for user_b is completely independent.
    user_b_resp = await service.record_play_event(
        user_id=user_b_id,
        request=_make_request(
            track_2_id,
            idempotency_key=key,
            played_ms=45_000,
            started_at=base_started + timedelta(seconds=10),
            source=None,
        ),
    )
    assert user_b_resp.recorded is True
    assert user_b_resp.reason == "recorded"
    assert user_b_resp.event is not None
    assert user_b_resp.event.id != first.event.id

    assert await _count_events(db_session) == 3


async def test_service_existing_key_precedes_below_threshold_check(
    db_session: AsyncSession,
) -> None:
    user_a = await _create_user(db_session, "prec-a")
    user_b = await _create_user(db_session, "prec-b")
    track_1 = await _create_track(db_session, duration_ms=180_000, label="prec-t1")
    track_2 = await _create_track(db_session, duration_ms=180_000, label="prec-t2")
    user_a_id, user_b_id = user_a.id, user_b.id
    track_1_id, track_2_id = track_1.id, track_2.id
    service = _build_service(db_session)
    repo = PlaybackRepository(db_session)

    base_started = (datetime.now(UTC) - timedelta(minutes=5)).replace(microsecond=654_321)
    existing_key = "existing_below_01"

    recorded = await service.record_play_event(
        user_id=user_a_id,
        request=_make_request(
            track_1_id,
            idempotency_key=existing_key,
            played_ms=30_000,
            started_at=base_started,
            source="playlist",
        ),
    )
    assert recorded.recorded is True
    assert recorded.reason == "recorded"
    assert recorded.event is not None

    # Same track, below-threshold played_ms reusing existing key -> 409 conflict.
    with pytest.raises(AppError) as same_track_exc:
        await service.record_play_event(
            user_id=user_a_id,
            request=_make_request(
                track_1_id,
                idempotency_key=existing_key,
                played_ms=5_000,
                started_at=base_started,
                source="playlist",
            ),
        )
    assert same_track_exc.value.status_code == 409
    assert same_track_exc.value.code == "idempotency_key_conflict"
    assert db_session.in_transaction() is False

    # Different track + below-threshold played_ms reusing existing key -> 409 conflict.
    with pytest.raises(AppError) as diff_track_exc:
        await service.record_play_event(
            user_id=user_a_id,
            request=_make_request(
                track_2_id,
                idempotency_key=existing_key,
                played_ms=0,
                started_at=base_started + timedelta(seconds=30),
                source=None,
            ),
        )
    assert diff_track_exc.value.status_code == 409
    assert diff_track_exc.value.code == "idempotency_key_conflict"
    assert db_session.in_transaction() is False

    # User B remains isolated and receives below_threshold for the same key.
    user_b_resp = await service.record_play_event(
        user_id=user_b_id,
        request=_make_request(
            track_1_id,
            idempotency_key=existing_key,
            played_ms=5_000,
            started_at=base_started,
            source="playlist",
        ),
    )
    assert user_b_resp == PlayEventRecordResponse(
        recorded=False,
        reason="below_threshold",
        event=None,
    )

    # Original stored row for user A is unchanged and remains the sole event.
    stored = await repo.get_play_event_by_idempotency_key(
        user_id=user_a_id,
        idempotency_key=existing_key,
    )
    assert stored is not None
    assert stored.id == recorded.event.id
    assert stored.track_id == track_1_id
    assert stored.played_ms == 30_000
    assert stored.started_at.astimezone(UTC) == base_started
    assert stored.source == "playlist"
    assert await _count_events(db_session) == 1

    # Existing row matching all four canonical fields below threshold still deduplicates.
    legacy_key = "legacy_below_01"
    legacy_row = PlayEvent(
        user_id=user_a_id,
        track_id=track_1_id,
        idempotency_key=legacy_key,
        started_at=base_started,
        played_ms=5_000,
        source="player",
    )
    db_session.add(legacy_row)
    await db_session.commit()
    legacy_id = legacy_row.id

    dedup_below = await service.record_play_event(
        user_id=user_a_id,
        request=_make_request(
            track_1_id,
            idempotency_key=legacy_key,
            played_ms=5_000,
            started_at=base_started.astimezone(timezone(timedelta(hours=5, minutes=30))),
            source="player",
        ),
    )
    assert dedup_below.recorded is True
    assert dedup_below.reason == "deduplicated"
    assert dedup_below.event is not None
    assert dedup_below.event.id == legacy_id
    assert db_session.in_transaction() is False
    assert await _count_events(db_session) == 2


async def test_service_below_threshold_key_not_reserved_for_later_qualifying_event(
    db_session: AsyncSession,
) -> None:
    user = await _create_user(db_session, "unreserved-user")
    track = await _create_track(db_session, duration_ms=180_000, label="unreserved-track")
    user_id, track_id = user.id, track.id
    service = _build_service(db_session)
    repo = PlaybackRepository(db_session)

    base_started = (datetime.now(UTC) - timedelta(minutes=2)).replace(microsecond=222_333)
    reusable_key = "below_then_qual_01"

    below_resp = await service.record_play_event(
        user_id=user_id,
        request=_make_request(
            track_id,
            idempotency_key=reusable_key,
            played_ms=5_000,
            started_at=base_started,
            source="player",
        ),
    )
    assert below_resp == PlayEventRecordResponse(
        recorded=False,
        reason="below_threshold",
        event=None,
    )
    assert (
        await repo.get_play_event_by_idempotency_key(
            user_id=user_id,
            idempotency_key=reusable_key,
        )
        is None
    )
    assert await _count_events(db_session) == 0

    qualifying_resp = await service.record_play_event(
        user_id=user_id,
        request=_make_request(
            track_id,
            idempotency_key=reusable_key,
            played_ms=30_000,
            started_at=base_started,
            source="player",
        ),
    )
    assert qualifying_resp.recorded is True
    assert qualifying_resp.reason == "recorded"
    assert qualifying_resp.event is not None
    assert qualifying_resp.event.idempotency_key == reusable_key
    assert qualifying_resp.event.played_ms == 30_000
    assert await _count_events(db_session) == 1


async def test_service_concurrent_identical_retries_store_single_event(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    user = await _create_user(db_session, "gather-user")
    track = await _create_track(db_session, duration_ms=180_000, label="gather-track")
    session_factory = async_sessionmaker(
        bind=db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    started = datetime.now(UTC) - timedelta(minutes=3)
    key = "concurrent_retry_01"
    worker_count = 6
    barrier = asyncio.Barrier(worker_count)

    async def _attempt() -> PlayEventRecordResponse:
        async with session_factory() as worker_session:
            worker_service = _build_service(worker_session)
            req = _make_request(
                track.id,
                idempotency_key=key,
                played_ms=30_000,
                started_at=started,
                source="search",
            )
            await asyncio.wait_for(barrier.wait(), timeout=5.0)
            return await worker_service.record_play_event(user_id=user.id, request=req)

    tasks = [asyncio.create_task(_attempt()) for _ in range(worker_count)]
    try:
        results = await asyncio.wait_for(asyncio.gather(*tasks), timeout=5.0)
    finally:
        pending = [task for task in tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait_for(
                asyncio.gather(*pending, return_exceptions=True),
                timeout=5.0,
            )

    reasons = [r.reason for r in results]
    assert reasons.count("recorded") == 1
    assert reasons.count("deduplicated") == worker_count - 1
    event_ids = {r.event.id for r in results if r.event is not None}
    assert len(event_ids) == 1
    assert await _count_events(db_session) == 1


# ---------------------------------------------------------------------------
# Autobegun session compatibility, missing deps, and error recovery
# ---------------------------------------------------------------------------


async def test_service_autobegun_session_and_error_recovery(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    user = await _create_user(db_session, "autobegin-user")
    track = await _create_track(db_session, duration_ms=180_000, label="autobegin-track")
    user_id = user.id
    track_id = track.id
    raw_token = generate_session_token()
    now = datetime.now(UTC)
    auth_sess = Session(
        user_id=user_id,
        token_hash=hash_session_token(raw_token),
        created_at=now,
        expires_at=now + timedelta(hours=24),
        last_seen_at=now,
        revoked_at=None,
    )
    db_session.add(auth_sess)
    await db_session.commit()

    # AuthService.resolve_session skips last_seen_at write (< 300s), leaving session autobegun.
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
    ctx = await auth_service.resolve_session(raw_token)
    assert ctx is not None
    assert db_session.in_transaction() is True

    service = _build_service(db_session)
    started = now - timedelta(minutes=1)
    req = _make_request(track_id, idempotency_key="autobegin_key_01", started_at=started)
    first = await service.record_play_event(user_id=ctx.user.id, request=req)
    assert first.reason == "recorded"

    # Second autobegun read -> deduplicated retry succeeds cleanly.
    ctx = await auth_service.resolve_session(raw_token)
    assert ctx is not None
    assert db_session.in_transaction() is True
    retry = await service.record_play_event(user_id=ctx.user.id, request=req)
    assert retry.reason == "deduplicated"
    assert retry.event == first.event

    # Vanished row between ON CONFLICT DO NOTHING and SELECT -> 409 & session recovered.
    vanished_service = _build_service(
        db_session,
        playback_repo=_VanishedOnLookupPlaybackRepo(db_session),
    )
    with pytest.raises(AppError) as vanished_exc:
        await vanished_service.record_play_event(user_id=user_id, request=req)
    assert vanished_exc.value.status_code == 409
    assert vanished_exc.value.code == "idempotency_key_conflict"
    assert db_session.in_transaction() is False

    # Concurrent hard-delete after track lookup propagates FK IntegrityError and rolls back cleanly.
    fk_service = _build_service(
        db_session,
        catalog_repo=_HardDeleteBeforeInsertCatalogRepo(db_session, db_engine),
    )
    with pytest.raises(IntegrityError) as fk_exc:
        await fk_service.record_play_event(
            user_id=user_id,
            request=_make_request(track_id, idempotency_key="fk_race_key_01"),
        )
    assert getattr(fk_exc.value.orig, "sqlstate", None) == "23503"
    assert db_session.in_transaction() is False

    # Session remains usable after IntegrityError rollback.
    surviving_track = await _create_track(db_session, duration_ms=180_000, label="surviving")
    recovered = await service.record_play_event(
        user_id=user_id,
        request=_make_request(surviving_track.id, idempotency_key="recovered_key_01"),
    )
    assert recovered.reason == "recorded"
    assert await _count_events(db_session) == 1

    # Calling record_play_event without db_session/playback_repo fails loudly.
    url_only_service = PlaybackService(
        catalog_repo=CatalogRepository(db_session),
        storage=_UnusedStorage(),
        url_ttl_seconds=600,
    )
    with pytest.raises(RuntimeError, match="db_session and playback_repo"):
        await url_only_service.record_play_event(
            user_id=user_id,
            request=_make_request(surviving_track.id),
        )


# ---------------------------------------------------------------------------
# Recently played repository & service queries
# ---------------------------------------------------------------------------


async def test_repository_list_recently_played_dedup_ordering_ties_filtering_and_pagination(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    user_a = await _create_user(db_session, "rp-a")
    user_b = await _create_user(db_session, "rp-b")
    repo = PlaybackRepository(db_session)

    t1, t2, t3 = _id("track:1"), _id("track:2"), _id("track:3")
    draft_track = _id("track:10-draft")
    archived_track = _id("track:9-archived")

    # Empty history returns ([], 0).
    assert await repo.list_recently_played(user_id=user_a.id, page=1, page_size=20) == ([], 0)

    t_old = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    t_mid = datetime(2026, 12, 20, 11, 0, 0, tzinfo=UTC)
    t_new = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    spoofed_future = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)

    # Same track t1: older created_at has newer spoofed started_at and larger played_ms.
    # Newer created_at event must still win.
    t1_older = PlayEvent(
        id=uuid.UUID("ffffffff-0000-0000-0000-000000000001"),
        user_id=user_a.id,
        track_id=t1,
        idempotency_key="rp_t1_older_0001",
        started_at=spoofed_future,
        played_ms=120_000,
        source="search",
        created_at=t_old,
    )
    t1_latest = PlayEvent(
        id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        user_id=user_a.id,
        track_id=t1,
        idempotency_key="rp_t1_latest_002",
        started_at=t_old,
        played_ms=30_000,
        source="playlist",
        created_at=t_new,
    )

    # Same track t2 with identical created_at: greater UUID id wins deterministically.
    t2_low_id = PlayEvent(
        id=uuid.UUID("10000000-0000-0000-0000-000000000001"),
        user_id=user_a.id,
        track_id=t2,
        idempotency_key="rp_t2_tie_low_01",
        started_at=spoofed_future,
        played_ms=90_000,
        source="album",
        created_at=t_mid,
    )
    t2_high_id = PlayEvent(
        id=uuid.UUID("90000000-0000-0000-0000-000000000002"),
        user_id=user_a.id,
        track_id=t2,
        idempotency_key="rp_t2_tie_high_2",
        started_at=t_old,
        played_ms=35_000,
        source="liked",
        created_at=t_mid,
    )

    # Different track t3 shares t_mid with t2_high_id (smaller id than t2_high_id -> after t2).
    t3_mid = PlayEvent(
        id=uuid.UUID("50000000-0000-0000-0000-000000000003"),
        user_id=user_a.id,
        track_id=t3,
        idempotency_key="rp_t3_mid_000003",
        started_at=spoofed_future,
        played_ms=40_000,
        source=None,
        created_at=t_mid,
    )

    # Draft, archived, and other-user events must be excluded from rows and total.
    draft_ev = PlayEvent(
        user_id=user_a.id,
        track_id=draft_track,
        idempotency_key="rp_draft_0000001",
        started_at=spoofed_future,
        played_ms=30_000,
        source="home",
        created_at=spoofed_future,
    )
    archived_ev = PlayEvent(
        user_id=user_a.id,
        track_id=archived_track,
        idempotency_key="rp_archived_0001",
        started_at=spoofed_future,
        played_ms=30_000,
        source="home",
        created_at=spoofed_future,
    )
    user_b_ev = PlayEvent(
        user_id=user_b.id,
        track_id=_id("track:4"),
        idempotency_key="rp_user_b_000001",
        started_at=spoofed_future,
        played_ms=30_000,
        source="home",
        created_at=spoofed_future,
    )

    db_session.add_all(
        [t1_older, t1_latest, t2_low_id, t2_high_id, t3_mid, draft_ev, archived_ev, user_b_ev]
    )
    await db_session.commit()

    # Count SQL statements executed to confirm selectinload avoids N+1 queries.
    sql_statements: list[str] = []

    def _capture_sql(*args: object) -> None:
        sql_statements.append(str(args[2]))

    event.listen(db_engine.sync_engine, "before_cursor_execute", _capture_sql)
    try:
        rows, total = await repo.list_recently_played(user_id=user_a.id, page=1, page_size=20)
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _capture_sql)

    # Distinct published tracks for user_a = 3 (not 5 raw published rows, not 7 total user_a rows).
    assert total == 3
    assert [r.id for r in rows] == [t1_latest.id, t2_high_id.id, t3_mid.id]
    assert [r.track_id for r in rows] == [t1, t2, t3]
    assert rows[0].played_ms == 30_000
    assert rows[0].source == "playlist"
    assert rows[1].played_ms == 35_000
    assert rows[1].source == "liked"
    assert rows[2].source is None
    # Constant query count (count + ranked select + batched selectinloads), no N+1.
    assert len(sql_statements) <= 8

    # Repeated calls are deterministic and eager-loaded relationships satisfy lazy="raise".
    rows_repeat, total_repeat = await repo.list_recently_played(
        user_id=user_a.id,
        page=1,
        page_size=20,
    )
    assert total_repeat == 3
    assert [r.id for r in rows_repeat] == [t1_latest.id, t2_high_id.id, t3_mid.id]
    for row in rows_repeat:
        assert row.track.album.title
        assert len(row.track.artist_credits) >= 1
        assert row.track.artist_credits[0].artist.name
        assert all(tg.genre.slug for tg in row.track.track_genres)

    # Pagination is applied after deduplication.
    page_1, total_1 = await repo.list_recently_played(user_id=user_a.id, page=1, page_size=2)
    page_2, total_2 = await repo.list_recently_played(user_id=user_a.id, page=2, page_size=2)
    page_99, total_99 = await repo.list_recently_played(user_id=user_a.id, page=99, page_size=2)
    assert (total_1, total_2, total_99) == (3, 3, 3)
    assert [r.id for r in page_1] == [t1_latest.id, t2_high_id.id]
    assert [r.id for r in page_2] == [t3_mid.id]
    assert page_99 == []

    # User B sees only their own published history.
    b_rows, b_total = await repo.list_recently_played(user_id=user_b.id, page=1, page_size=20)
    assert b_total == 1
    assert [r.id for r in b_rows] == [user_b_ev.id]


async def test_service_list_recently_played_mapping_read_only_and_missing_repo(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    user = await _create_user(db_session, "rp-svc")
    track_id = _id("track:1")

    server_created_at = datetime(2026, 12, 21, 14, 0, 0, tzinfo=UTC)
    client_started_at = datetime(2026, 12, 21, 13, 30, 0, tzinfo=UTC)
    db_session.add(
        PlayEvent(
            user_id=user.id,
            track_id=track_id,
            idempotency_key="rp_svc_event_001",
            started_at=client_started_at,
            played_ms=42_000,
            source="queue",
            created_at=server_created_at,
        )
    )
    await db_session.commit()

    commit_calls = 0
    rollback_calls = 0
    orig_commit = db_session.commit
    orig_rollback = db_session.rollback

    async def _spy_commit() -> None:
        nonlocal commit_calls
        commit_calls += 1
        await orig_commit()

    async def _spy_rollback() -> None:
        nonlocal rollback_calls
        rollback_calls += 1
        await orig_rollback()

    monkeypatch.setattr(db_session, "commit", _spy_commit)
    monkeypatch.setattr(db_session, "rollback", _spy_rollback)

    service = _build_service(db_session)
    result = await service.list_recently_played(user_id=user.id, page=1, page_size=10)
    assert commit_calls == 0
    assert rollback_calls == 0
    assert result.page == 1
    assert result.page_size == 10
    assert result.total == 1
    assert len(result.items) == 1

    item = result.items[0]
    assert item.played_at.astimezone(UTC) == server_created_at
    assert item.played_at.astimezone(UTC) != client_started_at
    assert item.played_ms == 42_000
    assert item.source == "queue"
    assert item.track.id == track_id
    assert item.track.title == "Glass Skyline"
    assert item.track.duration_ms == 214_000
    assert item.track.album.title
    assert len(item.track.artists) >= 1
    assert len(item.track.genres) >= 1

    # Calling list_recently_played without playback_repo fails loudly.
    url_only_service = PlaybackService(
        catalog_repo=CatalogRepository(db_session),
        storage=_UnusedStorage(),
        url_ttl_seconds=600,
    )
    with pytest.raises(RuntimeError, match="playback_repo"):
        await url_only_service.list_recently_played(user_id=user.id, page=1, page_size=10)
