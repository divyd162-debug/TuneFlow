"""CLI script to rebuild all PostgreSQL Full-Text Search vectors idempotently.

Usage (from ``backend/``):
    python -m scripts.reindex_search
"""

import asyncio
import sys
import uuid
from collections.abc import Awaitable, Callable, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory, engine
from app.models.catalog import Album, Artist, Track
from app.modules.search.indexer import (
    recompute_albums_search_vectors,
    recompute_artists_search_vectors,
    recompute_tracks_search_vectors,
)

DEFAULT_BATCH_SIZE = 500


async def _recompute_in_batches(
    session: AsyncSession,
    ids: Sequence[uuid.UUID],
    recompute_fn: Callable[[AsyncSession, Sequence[uuid.UUID]], Awaitable[int]],
    *,
    batch_size: int,
    label: str,
) -> int:
    total_updated = 0
    total_ids = len(ids)
    for start in range(0, total_ids, batch_size):
        batch = ids[start : start + batch_size]
        updated = await recompute_fn(session, batch)
        total_updated += updated
        print(f"Reindexed {label}: {min(start + len(batch), total_ids)}/{total_ids}")
    return total_updated


async def reindex_all_search_vectors(
    session: AsyncSession,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> tuple[int, int, int]:
    """Recompute search vectors for all artists, albums, and tracks inside ``session``."""
    if batch_size <= 0:
        raise ValueError("batch_size must be a positive integer")

    artist_ids = list(
        (await session.execute(select(Artist.id).order_by(Artist.id))).scalars().all()
    )
    album_ids = list((await session.execute(select(Album.id).order_by(Album.id))).scalars().all())
    track_ids = list((await session.execute(select(Track.id).order_by(Track.id))).scalars().all())

    artists_updated = await _recompute_in_batches(
        session,
        artist_ids,
        recompute_artists_search_vectors,
        batch_size=batch_size,
        label="artists",
    )
    albums_updated = await _recompute_in_batches(
        session,
        album_ids,
        recompute_albums_search_vectors,
        batch_size=batch_size,
        label="albums",
    )
    tracks_updated = await _recompute_in_batches(
        session,
        track_ids,
        recompute_tracks_search_vectors,
        batch_size=batch_size,
        label="tracks",
    )
    return artists_updated, albums_updated, tracks_updated


async def main() -> None:
    try:
        async with async_session_factory() as session, session.begin():
            artists_count, albums_count, tracks_count = await reindex_all_search_vectors(session)
        print(
            f"Search reindex complete: {artists_count} artists, "
            f"{albums_count} albums, {tracks_count} tracks updated."
        )
    except Exception as exc:
        print(f"Search reindex failed: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from exc
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
