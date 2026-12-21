"""Bounded operator CLI for pruning expired play_events rows by server created_at.

Usage (from ``backend/``):
    python -m scripts.cleanup_play_events --dry-run
    python -m scripts.cleanup_play_events --retention-days 90 --batch-size 1000
"""

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TextIO

from pydantic import ValidationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings

DEFAULT_BATCH_SIZE = 1000


@dataclass(frozen=True)
class CleanupResult:
    """Summary of a completed retention cleanup run."""

    batches_committed: int
    total_deleted: int


def _validate_positive_int(value: int, name: str) -> int:
    if isinstance(value, bool) or value < 1:
        raise ValueError(f"{name} must be a positive integer (>= 1)")
    return value


def _positive_int_arg(raw_value: str) -> int:
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Expected a positive integer, got {raw_value!r}") from exc
    if value < 1:
        raise argparse.ArgumentTypeError(f"Expected a positive integer (>= 1), got {value}")
    return value


def compute_retention_cutoff(
    *,
    retention_days: int,
    now: datetime | None = None,
) -> datetime:
    """Compute a single UTC retention cutoff timestamp from ``retention_days``."""
    validated_days = _validate_positive_int(retention_days, "retention_days")
    reference_now = datetime.now(UTC) if now is None else now
    if reference_now.tzinfo is None or reference_now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")
    return reference_now.astimezone(UTC) - timedelta(days=validated_days)


async def count_expired_play_events(
    session: AsyncSession,
    *,
    cutoff: datetime,
) -> int:
    """Count rows with ``created_at < cutoff`` inside a PostgreSQL read-only transaction.

    Expects ``session`` to be at transaction start (no prior query executed in the current
    transaction) so ``SET TRANSACTION READ ONLY`` applies cleanly.
    """
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("cutoff must be a timezone-aware datetime")
    from app.models.playback import PlayEvent

    await session.execute(text("SET TRANSACTION READ ONLY"))
    try:
        stmt = select(func.count()).select_from(PlayEvent).where(PlayEvent.created_at < cutoff)
        return int((await session.execute(stmt)).scalar_one())
    finally:
        await session.rollback()


async def _delete_single_batch(
    session: AsyncSession,
    *,
    cutoff: datetime,
    batch_size: int,
) -> int:
    """Atomically select, lock (SKIP LOCKED), and delete up to ``batch_size`` expired rows."""
    from app.models.playback import PlayEvent

    expired_batch = (
        select(PlayEvent.id)
        .where(PlayEvent.created_at < cutoff)
        .order_by(PlayEvent.created_at.asc(), PlayEvent.id.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
        .cte("expired_play_events_batch")
    )
    delete_stmt = (
        delete(PlayEvent)
        .where(PlayEvent.id.in_(select(expired_batch.c.id)))
        .execution_options(synchronize_session=False)
    )
    result = await session.execute(delete_stmt)
    rowcount = getattr(result, "rowcount", None)
    if rowcount is None or rowcount < 0:
        raise RuntimeError("Unexpected missing rowcount from play_events DELETE")
    return int(rowcount)


async def cleanup_play_events(
    session: AsyncSession,
    *,
    cutoff: datetime,
    batch_size: int = DEFAULT_BATCH_SIZE,
    on_batch: Callable[[int, int, int], None] | None = None,
) -> CleanupResult:
    """Delete ``play_events`` with ``created_at < cutoff`` in independently committed batches."""
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("cutoff must be a timezone-aware datetime")
    validated_batch_size = _validate_positive_int(batch_size, "batch_size")

    batches_committed = 0
    total_deleted = 0
    while True:
        try:
            deleted = await _delete_single_batch(
                session,
                cutoff=cutoff,
                batch_size=validated_batch_size,
            )
            if deleted == 0:
                await session.rollback()
                break
            await session.commit()
        except Exception:
            await session.rollback()
            raise

        batches_committed += 1
        total_deleted += deleted
        if on_batch is not None:
            on_batch(batches_committed, deleted, total_deleted)

    return CleanupResult(
        batches_committed=batches_committed,
        total_deleted=total_deleted,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for ``scripts.cleanup_play_events``."""
    parser = argparse.ArgumentParser(
        description=(
            "Prune TuneFlow play_events rows whose server-generated created_at is older than "
            "the retention cutoff."
        )
    )
    parser.add_argument(
        "--retention-days",
        type=_positive_int_arg,
        default=None,
        help=(
            "Positive integer retention window in days "
            "(defaults to PLAY_EVENTS_RETENTION_DAYS setting)."
        ),
    )
    parser.add_argument(
        "--batch-size",
        type=_positive_int_arg,
        default=DEFAULT_BATCH_SIZE,
        help=f"Positive integer max rows deleted per batch (default: {DEFAULT_BATCH_SIZE}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report eligible row count in a read-only transaction without deleting any rows.",
    )
    return parser


async def run_cleanup_cli(
    args: argparse.Namespace,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    dispose_engine: Callable[[], Awaitable[None]] | None = None,
    now: datetime | None = None,
    retention_days_default: int | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    """Execute the retention cleanup CLI workflow and return a process exit code."""
    factory: async_sessionmaker[AsyncSession] | None = session_factory
    disposer: Callable[[], Awaitable[None]] | None = dispose_engine

    batches_committed = 0
    total_deleted = 0
    exit_code = 0

    def _record_and_print_batch(batch_number: int, deleted: int, cumulative: int) -> None:
        nonlocal batches_committed, total_deleted
        batches_committed = batch_number
        total_deleted = cumulative
        print(
            f"Batch {batch_number}: deleted {deleted} rows (cumulative={cumulative})",
            file=out,
        )

    try:
        retention_days = (
            args.retention_days
            if args.retention_days is not None
            else (
                get_settings().play_events_retention_days
                if retention_days_default is None
                else retention_days_default
            )
        )
        batch_size = _validate_positive_int(args.batch_size, "batch_size")
        cutoff = compute_retention_cutoff(retention_days=retention_days, now=now)

        if factory is None or disposer is None:
            from app.core.database import async_session_factory, engine

            if factory is None:
                factory = async_session_factory
            if disposer is None:
                disposer = engine.dispose

        mode_label = " (dry-run)" if args.dry_run else ""
        print(
            f"Play event cleanup{mode_label}: retention_days={retention_days}, "
            f"cutoff={cutoff.isoformat()}, batch_size={batch_size}",
            file=out,
        )

        async with factory() as session:
            if args.dry_run:
                eligible = await count_expired_play_events(session, cutoff=cutoff)
                print(f"Eligible rows for deletion: {eligible}", file=out)
                print(
                    "Dry run complete: no rows were deleted. Eligible count is point-in-time "
                    "and may change before an actual cleanup run.",
                    file=out,
                )
            else:
                result = await cleanup_play_events(
                    session,
                    cutoff=cutoff,
                    batch_size=batch_size,
                    on_batch=_record_and_print_batch,
                )
        if not args.dry_run:
            print(
                f"Play event cleanup complete: {result.total_deleted} rows deleted across "
                f"{result.batches_committed} batch(es).",
                file=out,
            )
    except ValidationError:
        print("Play event cleanup configuration failed: ValidationError", file=err)
        exit_code = 1
    except ValueError as exc:
        print(f"Error: {exc}", file=err)
        exit_code = 1
    except Exception as exc:
        if args.dry_run:
            print(f"Play event cleanup dry-run failed: {type(exc).__name__}", file=err)
        else:
            print(
                f"Play event cleanup failed after {batches_committed} committed batch(es) "
                f"({total_deleted} rows deleted): {type(exc).__name__}",
                file=err,
            )
        exit_code = 1
    finally:
        if disposer is not None:
            try:
                await disposer()
            except Exception as exc:
                print(
                    f"Play event cleanup resource disposal failed: {type(exc).__name__}",
                    file=err,
                )
                exit_code = 1
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return asyncio.run(run_cleanup_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
