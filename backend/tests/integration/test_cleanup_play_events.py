import asyncio
import io
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.catalog import Track
from app.models.playback import PlayEvent
from app.models.playlist import Playlist
from app.models.user import User
from scripts import cleanup_play_events as cleanup_module
from scripts.cleanup_play_events import (
    _delete_single_batch,
    build_parser,
    cleanup_play_events,
    compute_retention_cutoff,
    count_expired_play_events,
    run_cleanup_cli,
)
from scripts.seed import _id, seed_catalog


async def _create_user_and_playlist(
    session: AsyncSession,
    label: str,
) -> tuple[User, Playlist]:
    user = User(
        email=f"cleanup-{label}-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="not-a-real-hash",
        display_name=f"Cleanup {label}",
        role="listener",
        is_active=True,
    )
    session.add(user)
    await session.flush()
    playlist = Playlist(
        owner_id=user.id,
        name=f"Playlist {label}",
        visibility="private",
    )
    session.add(playlist)
    await session.flush()
    return user, playlist


def _make_event(
    *,
    user_id: uuid.UUID,
    track_id: uuid.UUID,
    key: str,
    created_at: datetime,
    started_at: datetime,
) -> PlayEvent:
    return PlayEvent(
        user_id=user_id,
        track_id=track_id,
        idempotency_key=key,
        started_at=started_at,
        played_ms=30_000,
        source="player",
        created_at=created_at,
    )


async def test_retention_cutoff_uses_created_at_only_and_preserves_other_tables(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    user, playlist = await _create_user_and_playlist(db_session, "cutoff")
    track_id = _id("track:1")

    fixed_now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    cutoff = compute_retention_cutoff(retention_days=90, now=fixed_now)

    old_started_recent_created = _make_event(
        user_id=user.id,
        track_id=track_id,
        key="old_started_recent_created",
        created_at=cutoff + timedelta(seconds=1),
        started_at=cutoff - timedelta(days=365),
    )
    exact_cutoff = _make_event(
        user_id=user.id,
        track_id=track_id,
        key="exact_cutoff_boundary",
        created_at=cutoff,
        started_at=cutoff - timedelta(days=30),
    )
    just_before_cutoff = _make_event(
        user_id=user.id,
        track_id=track_id,
        key="one_microsecond_before",
        created_at=cutoff - timedelta(microseconds=1),
        started_at=fixed_now,
    )
    much_older_recent_started = _make_event(
        user_id=user.id,
        track_id=track_id,
        key="expired_recent_started",
        created_at=cutoff - timedelta(days=10),
        started_at=fixed_now,
    )
    db_session.add_all(
        [
            old_started_recent_created,
            exact_cutoff,
            just_before_cutoff,
            much_older_recent_started,
        ]
    )
    await db_session.commit()

    session_factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as cleanup_session:
        result = await cleanup_play_events(cleanup_session, cutoff=cutoff, batch_size=10)

    assert result.batches_committed == 1
    assert result.total_deleted == 2

    remaining_keys = set(
        (await db_session.execute(select(PlayEvent.idempotency_key))).scalars().all()
    )
    assert remaining_keys == {"old_started_recent_created", "exact_cutoff_boundary"}

    # Unrelated rows remain intact.
    assert await db_session.get(User, user.id) is not None
    assert await db_session.get(Track, track_id) is not None
    assert await db_session.get(Playlist, playlist.id) is not None


async def test_multi_batch_deletion_idempotent_rerun_and_dry_run_read_only(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    user, _ = await _create_user_and_playlist(db_session, "batch")
    track_id = _id("track:1")

    fixed_now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    cutoff = compute_retention_cutoff(retention_days=90, now=fixed_now)

    expired = [
        _make_event(
            user_id=user.id,
            track_id=track_id,
            key=f"expired_{idx}",
            created_at=cutoff - timedelta(days=idx + 1),
            started_at=fixed_now,
        )
        for idx in range(5)
    ]
    retained = [
        _make_event(
            user_id=user.id,
            track_id=track_id,
            key=f"retained_{idx}",
            created_at=cutoff + timedelta(days=idx),
            started_at=cutoff - timedelta(days=200),
        )
        for idx in range(2)
    ]
    db_session.add_all([*expired, *retained])
    await db_session.commit()

    session_factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)

    # Dry run reads in a read-only transaction and never mutates state.
    async with session_factory() as ro_session:
        assert await count_expired_play_events(ro_session, cutoff=cutoff) == 5
    async with session_factory() as ro_session:
        assert await count_expired_play_events(ro_session, cutoff=cutoff) == 5

    # Verify PostgreSQL enforces READ ONLY on the dry-run transaction directly.
    async with session_factory() as check_ro_session:
        await check_ro_session.execute(text("SET TRANSACTION READ ONLY"))
        assert (
            await check_ro_session.execute(text("SHOW transaction_read_only"))
        ).scalar_one() == "on"
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await check_ro_session.execute(delete(PlayEvent))
        await check_ro_session.rollback()

    # Full CLI dry-run reports 5 eligible rows without deleting anything.
    disposed = 0

    async def _dispose() -> None:
        nonlocal disposed
        disposed += 1

    dry_out, dry_err = io.StringIO(), io.StringIO()
    dry_code = await run_cleanup_cli(
        build_parser().parse_args(["--retention-days", "90", "--batch-size", "2", "--dry-run"]),
        session_factory=session_factory,
        dispose_engine=_dispose,
        now=fixed_now,
        out=dry_out,
        err=dry_err,
    )
    assert dry_code == 0
    assert disposed == 1
    assert dry_err.getvalue() == ""
    assert "Eligible rows for deletion: 5" in dry_out.getvalue()
    assert "no rows were deleted" in dry_out.getvalue()

    total_after_dry_run = (
        await db_session.execute(select(func.count()).select_from(PlayEvent))
    ).scalar_one()
    assert total_after_dry_run == 7

    # Actual cleanup deletes 5 rows across 3 independent batches [2, 2, 1].
    batch_log: list[tuple[int, int, int]] = []
    async with session_factory() as cleanup_session:
        result = await cleanup_play_events(
            cleanup_session,
            cutoff=cutoff,
            batch_size=2,
            on_batch=lambda b, d, c: batch_log.append((b, d, c)),
        )
    assert result.batches_committed == 3
    assert result.total_deleted == 5
    assert batch_log == [(1, 2, 2), (2, 2, 4), (3, 1, 5)]

    remaining_keys = set(
        (await db_session.execute(select(PlayEvent.idempotency_key))).scalars().all()
    )
    assert remaining_keys == {"retained_0", "retained_1"}

    # Second run is idempotent with zero deletions.
    async with session_factory() as rerun_session:
        rerun = await cleanup_play_events(rerun_session, cutoff=cutoff, batch_size=2)
    assert rerun.batches_committed == 0
    assert rerun.total_deleted == 0


async def test_failed_later_batch_rolls_back_while_earlier_batch_stays_committed(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    user, _ = await _create_user_and_playlist(db_session, "rollback")
    track_id = _id("track:1")

    fixed_now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    cutoff = compute_retention_cutoff(retention_days=90, now=fixed_now)
    db_session.add_all(
        [
            _make_event(
                user_id=user.id,
                track_id=track_id,
                key=f"rb_exp_{idx}",
                created_at=cutoff - timedelta(days=5 - idx),
                started_at=fixed_now,
            )
            for idx in range(4)
        ]
    )
    await db_session.commit()

    session_factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    calls = 0

    async def _delete_then_fail_on_second_batch(
        session: AsyncSession,
        *,
        cutoff: datetime,
        batch_size: int,
    ) -> int:
        nonlocal calls
        calls += 1
        deleted = await _delete_single_batch(session, cutoff=cutoff, batch_size=batch_size)
        if calls == 2:
            # Fail after executing the DELETE inside batch 2 so rollback must undo it.
            raise RuntimeError("postgresql+psycopg://secret_user:secret_pass@host/db")
        return deleted

    monkeypatch.setattr(
        cleanup_module,
        "_delete_single_batch",
        _delete_then_fail_on_second_batch,
    )

    disposed = 0

    async def _dispose() -> None:
        nonlocal disposed
        disposed += 1

    out, err = io.StringIO(), io.StringIO()
    exit_code = await run_cleanup_cli(
        build_parser().parse_args(["--retention-days", "90", "--batch-size", "2"]),
        session_factory=session_factory,
        dispose_engine=_dispose,
        now=fixed_now,
        out=out,
        err=err,
    )

    assert exit_code == 1
    assert disposed == 1
    assert "secret_pass" not in (out.getvalue() + err.getvalue())
    assert "after 1 committed batch(es) (2 rows deleted): RuntimeError" in err.getvalue()

    # Batch 1 (oldest 2 rows: rb_exp_0, rb_exp_1) stayed committed; batch 2 rolled back cleanly.
    async with session_factory() as verify_session:
        remaining = set(
            (await verify_session.execute(select(PlayEvent.idempotency_key))).scalars().all()
        )
    assert remaining == {"rb_exp_2", "rb_exp_3"}


async def test_concurrent_cleanup_skips_locked_batch_without_deadlock_or_overlap(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    user, _ = await _create_user_and_playlist(db_session, "concurrent")
    track_id = _id("track:1")

    fixed_now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    cutoff = compute_retention_cutoff(retention_days=90, now=fixed_now)
    db_session.add_all(
        [
            _make_event(
                user_id=user.id,
                track_id=track_id,
                key=f"conc_exp_{idx}",
                created_at=cutoff - timedelta(days=4 - idx),
                started_at=fixed_now,
            )
            for idx in range(4)
        ]
    )
    await db_session.commit()

    session_factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    session_a_locked = asyncio.Event()
    release_session_a = asyncio.Event()

    async def _worker_a() -> int:
        async with session_factory() as sess_a:
            try:
                deleted = await _delete_single_batch(sess_a, cutoff=cutoff, batch_size=2)
                session_a_locked.set()
                await asyncio.wait_for(release_session_a.wait(), timeout=5.0)
                await sess_a.commit()
                return deleted
            except Exception:
                await sess_a.rollback()
                raise

    task_a = asyncio.create_task(_worker_a())
    try:
        await asyncio.wait_for(session_a_locked.wait(), timeout=5.0)
        # While worker A still holds row locks on the oldest 2 rows, worker B skips them.
        async with session_factory() as sess_b:
            deleted_b = await asyncio.wait_for(
                _delete_single_batch(sess_b, cutoff=cutoff, batch_size=2),
                timeout=5.0,
            )
            await sess_b.commit()
        release_session_a.set()
        deleted_a = await asyncio.wait_for(task_a, timeout=5.0)
    finally:
        release_session_a.set()
        if not task_a.done():
            task_a.cancel()
            await asyncio.gather(task_a, return_exceptions=True)

    assert deleted_a == 2
    assert deleted_b == 2
    assert deleted_a + deleted_b == 4

    async with session_factory() as verify_session:
        remaining = (
            await verify_session.execute(select(func.count()).select_from(PlayEvent))
        ).scalar_one()
    assert remaining == 0
