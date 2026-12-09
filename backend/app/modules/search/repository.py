"""PostgreSQL Full-Text Search repository with 4-tier relevance ranking."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import ColumnElement, case, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, selectinload

from app.models.catalog import Album, AlbumArtist, Artist, Track, TrackArtist, TrackGenre
from app.modules.catalog.repository import album_has_published_track, artist_has_published_track
from app.modules.search.query import ParsedSearchQuery

_SIMPLE_REGCONFIG: ColumnElement[Any] = literal_column("'simple'")
_FTS_WEIGHTS: ColumnElement[Any] = literal_column("'{0.1, 0.2, 0.4, 1.0}'::float4[]")
_TRACK_METADATA_WEIGHTS: ColumnElement[Any] = literal_column("'{b,c,d}'::\"char\"[]")
_ALBUM_METADATA_WEIGHTS: ColumnElement[Any] = literal_column("'{b}'::\"char\"[]")


def _build_ranking_clauses(
    *,
    primary_col: InstrumentedAttribute[str],
    search_vector_col: InstrumentedAttribute[Any],
    parsed: ParsedSearchQuery,
    metadata_weights: ColumnElement[Any] | None = None,
) -> tuple[ColumnElement[bool], ColumnElement[int], ColumnElement[float]]:
    """Build shared match predicate, 4-tier rank expression, and ts_rank_cd score."""
    tsquery_expr = func.to_tsquery(_SIMPLE_REGCONFIG, parsed.prefix_tsquery)
    exact_cond = func.lower(primary_col) == parsed.exact_lower
    prefix_cond = func.lower(primary_col).like(parsed.prefix_like, escape="\\")
    fts_cond = search_vector_col.op("@@")(tsquery_expr)

    match_cond = or_(exact_cond, prefix_cond, fts_cond)

    whens: list[tuple[ColumnElement[bool], int]] = [
        (exact_cond, 4),
        (prefix_cond, 3),
    ]
    if metadata_weights is not None:
        metadata_cond = func.ts_filter(search_vector_col, metadata_weights).op("@@")(tsquery_expr)
        whens.append((metadata_cond, 2))

    tier_expr = case(*whens, else_=1)
    rank_expr = func.ts_rank_cd(_FTS_WEIGHTS, search_vector_col, tsquery_expr)
    return match_cond, tier_expr, rank_expr


class SearchRepository:
    """Read-only database search across published tracks, albums, and artists."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _count_and_fetch(
        self,
        *,
        entity: type[Any],
        filters: Sequence[ColumnElement[bool]],
        order_by: Sequence[ColumnElement[Any]],
        options: Sequence[Any],
        page: int,
        page_size: int,
    ) -> tuple[list[Any], int]:
        count_stmt = select(func.count(entity.id)).where(*filters)
        total = int((await self._session.execute(count_stmt)).scalar_one())
        offset = (page - 1) * page_size
        if total == 0 or offset >= total:
            return [], total

        stmt = (
            select(entity)
            .where(*filters)
            .options(*options)
            .order_by(*order_by)
            .offset(offset)
            .limit(page_size)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all()), total

    async def search_tracks(
        self,
        *,
        parsed: ParsedSearchQuery,
        page: int,
        page_size: int,
    ) -> tuple[list[Track], int]:
        """Search published tracks ordered by exact > prefix > metadata > FTS > tie-breakers."""
        if parsed.is_empty:
            return [], 0

        match_cond, tier_expr, rank_expr = _build_ranking_clauses(
            primary_col=Track.title,
            search_vector_col=Track.search_vector,
            parsed=parsed,
            metadata_weights=_TRACK_METADATA_WEIGHTS,
        )
        filters = [Track.status == "published", match_cond]
        options = [
            selectinload(Track.album),
            selectinload(Track.artist_credits).selectinload(TrackArtist.artist),
            selectinload(Track.track_genres).selectinload(TrackGenre.genre),
        ]
        order_by = (
            tier_expr.desc(),
            rank_expr.desc(),
            Track.created_at.desc(),
            Track.id.asc(),
        )
        return await self._count_and_fetch(
            entity=Track,
            filters=filters,
            order_by=order_by,
            options=options,
            page=page,
            page_size=page_size,
        )

    async def search_albums(
        self,
        *,
        parsed: ParsedSearchQuery,
        page: int,
        page_size: int,
    ) -> tuple[list[Album], int]:
        """Search published albums ordered by exact > prefix > artist credits > FTS."""
        if parsed.is_empty:
            return [], 0

        match_cond, tier_expr, rank_expr = _build_ranking_clauses(
            primary_col=Album.title,
            search_vector_col=Album.search_vector,
            parsed=parsed,
            metadata_weights=_ALBUM_METADATA_WEIGHTS,
        )
        filters = [album_has_published_track(), match_cond]
        options = [
            selectinload(Album.artist_credits).selectinload(AlbumArtist.artist),
        ]
        order_by = (
            tier_expr.desc(),
            rank_expr.desc(),
            Album.release_date.desc().nulls_last(),
            Album.title.asc(),
            Album.id.asc(),
        )
        return await self._count_and_fetch(
            entity=Album,
            filters=filters,
            order_by=order_by,
            options=options,
            page=page,
            page_size=page_size,
        )

    async def search_artists(
        self,
        *,
        parsed: ParsedSearchQuery,
        page: int,
        page_size: int,
    ) -> tuple[list[Artist], int]:
        """Search published artists ordered by exact > prefix > FTS (name + bio)."""
        if parsed.is_empty:
            return [], 0

        match_cond, tier_expr, rank_expr = _build_ranking_clauses(
            primary_col=Artist.name,
            search_vector_col=Artist.search_vector,
            parsed=parsed,
            metadata_weights=None,
        )
        filters = [artist_has_published_track(), match_cond]
        order_by = (
            tier_expr.desc(),
            rank_expr.desc(),
            Artist.name.asc(),
            Artist.id.asc(),
        )
        return await self._count_and_fetch(
            entity=Artist,
            filters=filters,
            order_by=order_by,
            options=(),
            page=page,
            page_size=page_size,
        )
