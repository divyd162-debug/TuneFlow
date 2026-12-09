"""Transactional search-vector maintenance for PostgreSQL Full-Text Search.

Callers must invoke the appropriate sync helper within the same ``AsyncSession``
transaction whenever catalog records or association tables change:

- Track metadata (``title``, ``album_id``), ``track_artists``, or ``track_genres``
  changes -> :func:`sync_after_track_change` (or :func:`recompute_tracks_search_vectors`).
  When deleting rows from ``track_artists`` or ``track_genres``, retain the affected
  ``track_id`` so the track vector can be recomputed after the relationship is removed.
- Album metadata (``title``) or ``album_artists`` changes -> :func:`sync_after_album_change`.
  When deleting rows from ``album_artists``, retain the affected ``album_id`` so the
  album and its tracks can be recomputed after removal.
- Artist metadata (``name``, ``bio``) changes -> :func:`sync_after_artist_change`,
  which cascades updates to the artist, associated albums, and all tracks credited
  directly or through those albums.
- Genre metadata (``name``) changes -> :func:`sync_after_genre_change`, which
  refreshes all tracks associated with that genre through ``track_genres``.

Transaction & concurrency notes:
- Every function uses the caller's ``AsyncSession`` and never commits, rolls back,
  or opens a separate session.
- Updates execute as set-based PostgreSQL ``UPDATE`` statements. Under PostgreSQL's
  default ``READ COMMITTED`` isolation, each ``UPDATE`` acquires row-level locks on
  the target rows and evaluates against the transaction's view of committed and
  in-transaction data.
"""

import uuid
from collections.abc import Sequence
from typing import Any, Literal, cast

from sqlalchemy import (
    ColumnElement,
    CursorResult,
    SQLColumnExpression,
    func,
    literal,
    literal_column,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import (
    Album,
    AlbumArtist,
    Artist,
    Genre,
    Track,
    TrackArtist,
    TrackGenre,
)


def _deduplicate_ids(ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """Return unique UUIDs preserving order."""
    return list(dict.fromkeys(ids))


def _weighted_tsvector(
    text_expr: SQLColumnExpression[str],
    weight: Literal["A", "B", "C", "D"],
) -> ColumnElement[Any]:
    """Build a weighted PostgreSQL 'simple' tsvector expression that is never NULL."""
    return func.setweight(
        func.to_tsvector(
            literal_column("'simple'"),
            func.coalesce(text_expr, ""),
        ),
        literal_column(f"'{weight}'"),
        type_=TSVECTOR,
    )


def _combine_vectors(*vectors: ColumnElement[Any]) -> ColumnElement[Any]:
    """Concatenate weighted tsvector expressions using PostgreSQL's || operator."""
    combined = vectors[0]
    for vector in vectors[1:]:
        combined = combined.op("||")(vector)
    return combined


async def recompute_artists_search_vectors(
    session: AsyncSession,
    artist_ids: Sequence[uuid.UUID],
) -> int:
    """Recompute ``artists.search_vector`` for the given artist IDs inside ``session``."""
    unique_ids = _deduplicate_ids(artist_ids)
    if not unique_ids:
        return 0

    await session.flush()

    search_expr = _combine_vectors(
        _weighted_tsvector(Artist.name, "A"),
        _weighted_tsvector(func.coalesce(Artist.bio, ""), "D"),
    )
    stmt = (
        update(Artist)
        .where(Artist.id.in_(unique_ids))
        .values(search_vector=search_expr, updated_at=Artist.updated_at)
    )
    result = cast(CursorResult[Any], await session.execute(stmt))
    return int(result.rowcount or 0)


async def recompute_albums_search_vectors(
    session: AsyncSession,
    album_ids: Sequence[uuid.UUID],
) -> int:
    """Recompute ``albums.search_vector`` for the given album IDs inside ``session``."""
    unique_ids = _deduplicate_ids(album_ids)
    if not unique_ids:
        return 0

    await session.flush()

    album_artists_subq = (
        select(
            func.string_agg(Artist.name, aggregate_order_by(literal(" "), AlbumArtist.artist_order))
        )
        .select_from(AlbumArtist)
        .join(Artist, Artist.id == AlbumArtist.artist_id)
        .where(AlbumArtist.album_id == Album.id)
        .correlate(Album)
        .scalar_subquery()
    )

    search_expr = _combine_vectors(
        _weighted_tsvector(Album.title, "A"),
        _weighted_tsvector(func.coalesce(album_artists_subq, ""), "B"),
    )
    stmt = (
        update(Album)
        .where(Album.id.in_(unique_ids))
        .values(search_vector=search_expr, updated_at=Album.updated_at)
    )
    result = cast(CursorResult[Any], await session.execute(stmt))
    return int(result.rowcount or 0)


async def recompute_tracks_search_vectors(
    session: AsyncSession,
    track_ids: Sequence[uuid.UUID],
) -> int:
    """Recompute ``tracks.search_vector`` for the given track IDs inside ``session``.

    Track documents combine:
    - Weight A: ``tracks.title``
    - Weight B: track-level artist credits (``track_artists`` -> ``artists.name``)
    - Weight C: ``albums.title`` and album-level artist credits
      (``album_artists`` -> ``artists.name``)
    - Weight D: genre names (``track_genres`` -> ``genres.name``)
    """
    unique_ids = _deduplicate_ids(track_ids)
    if not unique_ids:
        return 0

    await session.flush()

    track_artists_subq = (
        select(
            func.string_agg(Artist.name, aggregate_order_by(literal(" "), TrackArtist.artist_order))
        )
        .select_from(TrackArtist)
        .join(Artist, Artist.id == TrackArtist.artist_id)
        .where(TrackArtist.track_id == Track.id)
        .correlate(Track)
        .scalar_subquery()
    )

    album_title_subq = (
        select(Album.title).where(Album.id == Track.album_id).correlate(Track).scalar_subquery()
    )

    album_artists_subq = (
        select(
            func.string_agg(Artist.name, aggregate_order_by(literal(" "), AlbumArtist.artist_order))
        )
        .select_from(AlbumArtist)
        .join(Artist, Artist.id == AlbumArtist.artist_id)
        .where(AlbumArtist.album_id == Track.album_id)
        .correlate(Track)
        .scalar_subquery()
    )

    genres_subq = (
        select(func.string_agg(Genre.name, aggregate_order_by(literal(" "), Genre.name)))
        .select_from(TrackGenre)
        .join(Genre, Genre.id == TrackGenre.genre_id)
        .where(TrackGenre.track_id == Track.id)
        .correlate(Track)
        .scalar_subquery()
    )

    search_expr = _combine_vectors(
        _weighted_tsvector(Track.title, "A"),
        _weighted_tsvector(func.coalesce(track_artists_subq, ""), "B"),
        _weighted_tsvector(func.coalesce(album_title_subq, ""), "C"),
        _weighted_tsvector(func.coalesce(album_artists_subq, ""), "C"),
        _weighted_tsvector(func.coalesce(genres_subq, ""), "D"),
    )
    stmt = (
        update(Track)
        .where(Track.id.in_(unique_ids))
        .values(search_vector=search_expr, updated_at=Track.updated_at)
    )
    result = cast(CursorResult[Any], await session.execute(stmt))
    return int(result.rowcount or 0)


async def sync_after_track_change(session: AsyncSession, track_id: uuid.UUID) -> None:
    """Refresh the search vector for a single track after track or credit/genre changes."""
    await recompute_tracks_search_vectors(session, [track_id])


async def sync_after_album_change(session: AsyncSession, album_id: uuid.UUID) -> None:
    """Refresh the album search vector and all child track search vectors."""
    await recompute_albums_search_vectors(session, [album_id])
    track_ids_result = await session.execute(select(Track.id).where(Track.album_id == album_id))
    track_ids = list(track_ids_result.scalars().all())
    await recompute_tracks_search_vectors(session, track_ids)


async def sync_after_artist_change(session: AsyncSession, artist_id: uuid.UUID) -> None:
    """Refresh the artist vector and cascade to associated albums and tracks."""
    await recompute_artists_search_vectors(session, [artist_id])

    album_ids_result = await session.execute(
        select(AlbumArtist.album_id).where(AlbumArtist.artist_id == artist_id)
    )
    album_ids = list(album_ids_result.scalars().all())
    await recompute_albums_search_vectors(session, album_ids)

    direct_track_ids_result = await session.execute(
        select(TrackArtist.track_id).where(TrackArtist.artist_id == artist_id)
    )
    track_ids = list(direct_track_ids_result.scalars().all())

    if album_ids:
        album_track_ids_result = await session.execute(
            select(Track.id).where(Track.album_id.in_(album_ids))
        )
        track_ids.extend(album_track_ids_result.scalars().all())

    await recompute_tracks_search_vectors(session, track_ids)


async def sync_after_genre_change(session: AsyncSession, genre_id: uuid.UUID) -> int:
    """Refresh search vectors for all tracks associated with ``genre_id``."""
    track_ids_result = await session.execute(
        select(TrackGenre.track_id).where(TrackGenre.genre_id == genre_id)
    )
    track_ids = list(track_ids_result.scalars().all())
    return await recompute_tracks_search_vectors(session, track_ids)
