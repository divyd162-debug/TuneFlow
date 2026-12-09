import asyncio
import uuid

import pytest
from sqlalchemy import Text, cast, delete, func, literal_column, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.models.catalog import (
    Album,
    AlbumArtist,
    Artist,
    Genre,
    Track,
    TrackArtist,
    TrackGenre,
)
from app.modules.search.indexer import (
    recompute_albums_search_vectors,
    recompute_artists_search_vectors,
    recompute_tracks_search_vectors,
    sync_after_album_change,
    sync_after_artist_change,
    sync_after_genre_change,
    sync_after_track_change,
)
from scripts.reindex_search import reindex_all_search_vectors
from scripts.seed import _id, seed_catalog


async def _tsquery_matches_artist(session: AsyncSession, artist_id: uuid.UUID, q: str) -> bool:
    stmt = select(
        Artist.search_vector.op("@@")(func.to_tsquery(literal_column("'simple'"), q))
    ).where(Artist.id == artist_id)
    return bool((await session.execute(stmt)).scalar_one())


async def _tsquery_matches_album(session: AsyncSession, album_id: uuid.UUID, q: str) -> bool:
    stmt = select(
        Album.search_vector.op("@@")(func.to_tsquery(literal_column("'simple'"), q))
    ).where(Album.id == album_id)
    return bool((await session.execute(stmt)).scalar_one())


async def _tsquery_matches_track(session: AsyncSession, track_id: uuid.UUID, q: str) -> bool:
    stmt = select(
        Track.search_vector.op("@@")(func.to_tsquery(literal_column("'simple'"), q))
    ).where(Track.id == track_id)
    return bool((await session.execute(stmt)).scalar_one())


async def _track_rank(session: AsyncSession, track_id: uuid.UUID, q: str) -> float:
    stmt = select(
        func.ts_rank_cd(Track.search_vector, func.to_tsquery(literal_column("'simple'"), q))
    ).where(Track.id == track_id)
    return float((await session.execute(stmt)).scalar_one())


async def _create_sample_catalog(
    session: AsyncSession,
) -> dict[str, uuid.UUID]:
    track_artist = Artist(name="Mira Solis", bio="Analog modular textures")
    album_artist = Artist(name="Kaelen Vance", bio="Ambient tape loops")
    album = Album(title="Neon Horizons", album_type="album")
    genre = Genre(name="Electronic", slug=f"electronic-{uuid.uuid4().hex[:8]}")
    session.add_all([track_artist, album_artist, album, genre])
    await session.flush()

    session.add(
        AlbumArtist(
            album_id=album.id,
            artist_id=album_artist.id,
            artist_order=0,
            credit_role="primary",
        )
    )
    track = Track(
        title="Glass Skyline",
        album_id=album.id,
        duration_ms=210000,
        size_bytes=4200000,
        audio_key="demo/glass.mp3",
        license_name="CC0",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution="Mira Solis",
        status="published",
    )
    session.add(track)
    await session.flush()

    session.add(
        TrackArtist(
            track_id=track.id,
            artist_id=track_artist.id,
            artist_order=0,
            credit_role="primary",
        )
    )
    session.add(TrackGenre(track_id=track.id, genre_id=genre.id))
    await session.flush()

    return {
        "track_artist_id": track_artist.id,
        "album_artist_id": album_artist.id,
        "album_id": album.id,
        "track_id": track.id,
        "genre_id": genre.id,
    }


async def test_initial_indexing_weights_simple_config_and_dual_credits(
    db_session: AsyncSession,
) -> None:
    ids = await _create_sample_catalog(db_session)

    await recompute_artists_search_vectors(
        db_session, [ids["track_artist_id"], ids["album_artist_id"]]
    )
    await recompute_albums_search_vectors(db_session, [ids["album_id"]])
    await recompute_tracks_search_vectors(db_session, [ids["track_id"]])

    # Artists include name (A) and bio (D); 'simple' preserves 'solis' without English stemming.
    assert await _tsquery_matches_artist(db_session, ids["track_artist_id"], "mira & modular")
    assert await _tsquery_matches_artist(db_session, ids["track_artist_id"], "solis")
    assert not await _tsquery_matches_artist(db_session, ids["track_artist_id"], "soli")

    # Albums include title (A) and album artist credits (B).
    assert await _tsquery_matches_album(db_session, ids["album_id"], "neon & kaelen")

    # Tracks include title (A), track credits (B), album title (C), album credits (C), genres (D).
    assert await _tsquery_matches_track(
        db_session, ids["track_id"], "glass & mira & neon & kaelen & electronic"
    )

    # Track-level credit (Weight B) must rank strictly higher than album-level credit (Weight C).
    rank_track_artist = await _track_rank(db_session, ids["track_id"], "mira")
    rank_album_artist = await _track_rank(db_session, ids["track_id"], "kaelen")
    rank_title = await _track_rank(db_session, ids["track_id"], "glass")
    rank_genre = await _track_rank(db_session, ids["track_id"], "electronic")
    assert rank_title > rank_track_artist > rank_album_artist > rank_genre


async def test_track_title_update_refreshes_vector_and_removes_stale_tokens(
    db_session: AsyncSession,
) -> None:
    ids = await _create_sample_catalog(db_session)
    await sync_after_track_change(db_session, ids["track_id"])
    assert await _tsquery_matches_track(db_session, ids["track_id"], "glass")

    await db_session.execute(
        update(Track).where(Track.id == ids["track_id"]).values(title="Velvet Signal")
    )
    await sync_after_track_change(db_session, ids["track_id"])

    assert await _tsquery_matches_track(db_session, ids["track_id"], "velvet & signal")
    assert not await _tsquery_matches_track(db_session, ids["track_id"], "glass")


async def test_album_title_update_refreshes_album_and_child_tracks(
    db_session: AsyncSession,
) -> None:
    ids = await _create_sample_catalog(db_session)
    await sync_after_album_change(db_session, ids["album_id"])
    assert await _tsquery_matches_album(db_session, ids["album_id"], "horizons")
    assert await _tsquery_matches_track(db_session, ids["track_id"], "horizons")

    await db_session.execute(
        update(Album).where(Album.id == ids["album_id"]).values(title="Midnight Prism")
    )
    await sync_after_album_change(db_session, ids["album_id"])

    assert await _tsquery_matches_album(db_session, ids["album_id"], "midnight & prism")
    assert await _tsquery_matches_track(db_session, ids["track_id"], "midnight & prism")
    assert not await _tsquery_matches_album(db_session, ids["album_id"], "horizons")
    assert not await _tsquery_matches_track(db_session, ids["track_id"], "horizons")


async def test_artist_name_update_cascades_to_artist_albums_and_tracks(
    db_session: AsyncSession,
) -> None:
    ids = await _create_sample_catalog(db_session)
    await sync_after_artist_change(db_session, ids["track_artist_id"])
    await sync_after_artist_change(db_session, ids["album_artist_id"])

    # Update track-credited artist
    await db_session.execute(
        update(Artist).where(Artist.id == ids["track_artist_id"]).values(name="Lyra Arden")
    )
    await sync_after_artist_change(db_session, ids["track_artist_id"])

    assert await _tsquery_matches_artist(db_session, ids["track_artist_id"], "lyra & arden")
    assert await _tsquery_matches_track(db_session, ids["track_id"], "lyra & arden")
    assert not await _tsquery_matches_track(db_session, ids["track_id"], "mira")

    # Update album-credited artist -> cascades to album AND album's tracks
    await db_session.execute(
        update(Artist).where(Artist.id == ids["album_artist_id"]).values(name="Orion Vale")
    )
    await sync_after_artist_change(db_session, ids["album_artist_id"])

    assert await _tsquery_matches_artist(db_session, ids["album_artist_id"], "orion & vale")
    assert await _tsquery_matches_album(db_session, ids["album_id"], "orion & vale")
    assert await _tsquery_matches_track(db_session, ids["track_id"], "orion & vale")
    assert not await _tsquery_matches_album(db_session, ids["album_id"], "kaelen")
    assert not await _tsquery_matches_track(db_session, ids["track_id"], "kaelen")


async def test_relationship_add_and_remove_updates_vectors(
    db_session: AsyncSession,
) -> None:
    ids = await _create_sample_catalog(db_session)
    await recompute_artists_search_vectors(
        db_session, [ids["track_artist_id"], ids["album_artist_id"]]
    )
    await recompute_albums_search_vectors(db_session, [ids["album_id"]])
    await recompute_tracks_search_vectors(db_session, [ids["track_id"]])

    extra_artist = Artist(name="Soren Drift")
    extra_genre = Genre(name="Ambient", slug=f"ambient-{uuid.uuid4().hex[:8]}")
    db_session.add_all([extra_artist, extra_genre])
    await db_session.flush()

    # Add track_artists, album_artists, and track_genres
    db_session.add(
        TrackArtist(
            track_id=ids["track_id"],
            artist_id=extra_artist.id,
            artist_order=1,
            credit_role="featured",
        )
    )
    db_session.add(
        AlbumArtist(
            album_id=ids["album_id"],
            artist_id=extra_artist.id,
            artist_order=1,
            credit_role="featured",
        )
    )
    db_session.add(TrackGenre(track_id=ids["track_id"], genre_id=extra_genre.id))
    await sync_after_album_change(db_session, ids["album_id"])

    assert await _tsquery_matches_album(db_session, ids["album_id"], "soren")
    assert await _tsquery_matches_track(db_session, ids["track_id"], "soren & ambient")

    # Remove track_artists + track_genres while retaining track_id
    await db_session.execute(
        delete(TrackArtist).where(
            TrackArtist.track_id == ids["track_id"],
            TrackArtist.artist_id == extra_artist.id,
        )
    )
    await db_session.execute(
        delete(TrackGenre).where(
            TrackGenre.track_id == ids["track_id"],
            TrackGenre.genre_id == extra_genre.id,
        )
    )
    await sync_after_track_change(db_session, ids["track_id"])

    assert not await _tsquery_matches_track(db_session, ids["track_id"], "ambient")
    # Still matches Soren via album_artists (Weight C) until album_artists is removed
    assert await _tsquery_matches_track(db_session, ids["track_id"], "soren")

    # Remove album_artists while retaining album_id
    await db_session.execute(
        delete(AlbumArtist).where(
            AlbumArtist.album_id == ids["album_id"],
            AlbumArtist.artist_id == extra_artist.id,
        )
    )
    await sync_after_album_change(db_session, ids["album_id"])

    assert not await _tsquery_matches_album(db_session, ids["album_id"], "soren")
    assert not await _tsquery_matches_track(db_session, ids["track_id"], "soren")


async def test_empty_relationships_produce_non_null_vectors(
    db_session: AsyncSession,
) -> None:
    artist = Artist(name="Solo Voice", bio=None)
    album = Album(title="Uncredited Release", album_type="single")
    db_session.add_all([artist, album])
    await db_session.flush()

    track = Track(title="Lonely Signal", album_id=album.id, status="draft")
    db_session.add(track)
    await db_session.flush()

    await recompute_artists_search_vectors(db_session, [artist.id])
    await recompute_albums_search_vectors(db_session, [album.id])
    await recompute_tracks_search_vectors(db_session, [track.id])

    artist_vec = (
        await db_session.execute(
            select(cast(Artist.search_vector, Text)).where(Artist.id == artist.id)
        )
    ).scalar_one()
    album_vec = (
        await db_session.execute(
            select(cast(Album.search_vector, Text)).where(Album.id == album.id)
        )
    ).scalar_one()
    track_vec = (
        await db_session.execute(
            select(cast(Track.search_vector, Text)).where(Track.id == track.id)
        )
    ).scalar_one()

    assert artist_vec is not None
    assert album_vec is not None
    assert track_vec is not None
    assert await _tsquery_matches_artist(db_session, artist.id, "solo")
    assert await _tsquery_matches_album(db_session, album.id, "uncredited")
    assert await _tsquery_matches_track(db_session, track.id, "lonely & uncredited")


async def test_transaction_rollback_reverts_search_vector_and_catalog_changes(
    db_session: AsyncSession,
) -> None:
    ids = await _create_sample_catalog(db_session)
    await sync_after_track_change(db_session, ids["track_id"])
    await db_session.commit()

    await db_session.execute(
        update(Track).where(Track.id == ids["track_id"]).values(title="Ephemeral Rewrite")
    )
    await sync_after_track_change(db_session, ids["track_id"])
    assert await _tsquery_matches_track(db_session, ids["track_id"], "ephemeral")

    await db_session.rollback()

    assert not await _tsquery_matches_track(db_session, ids["track_id"], "ephemeral")
    assert await _tsquery_matches_track(db_session, ids["track_id"], "glass & skyline")


async def test_repeated_and_batch_recomputation_and_empty_sequences(
    db_session: AsyncSession,
) -> None:
    assert await recompute_artists_search_vectors(db_session, []) == 0
    assert await recompute_albums_search_vectors(db_session, []) == 0
    assert await recompute_tracks_search_vectors(db_session, []) == 0

    ids = await _create_sample_catalog(db_session)
    second_track = Track(title="Second Horizon", album_id=ids["album_id"], status="draft")
    db_session.add(second_track)
    await db_session.flush()

    updated_count = await recompute_tracks_search_vectors(
        db_session, [ids["track_id"], second_track.id, ids["track_id"]]
    )
    assert updated_count == 2

    first_pass = (
        await db_session.execute(
            select(cast(Track.search_vector, Text)).where(Track.id == ids["track_id"])
        )
    ).scalar_one()
    await recompute_tracks_search_vectors(db_session, [ids["track_id"], second_track.id])
    second_pass = (
        await db_session.execute(
            select(cast(Track.search_vector, Text)).where(Track.id == ids["track_id"])
        )
    ).scalar_one()
    assert first_pass == second_pass


async def test_concurrent_sessions_updating_independent_records(
    db_engine: AsyncEngine,
) -> None:
    session_factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, expire_on_commit=False
    )

    async with session_factory() as setup_session, setup_session.begin():
        a1 = Artist(name="Alpha Artist")
        a2 = Artist(name="Beta Artist")
        al = Album(title="Shared Album", album_type="album")
        setup_session.add_all([a1, a2, al])
        await setup_session.flush()
        t1 = Track(title="Alpha Track", album_id=al.id, status="draft")
        t2 = Track(title="Beta Track", album_id=al.id, status="draft")
        setup_session.add_all([t1, t2])
        await setup_session.flush()
        setup_session.add_all(
            [
                TrackArtist(track_id=t1.id, artist_id=a1.id, artist_order=0, credit_role="primary"),
                TrackArtist(track_id=t2.id, artist_id=a2.id, artist_order=0, credit_role="primary"),
            ]
        )
        await sync_after_artist_change(setup_session, a1.id)
        await sync_after_artist_change(setup_session, a2.id)

    async def _worker(artist_id: uuid.UUID, new_name: str) -> None:
        async with session_factory() as session, session.begin():
            await session.execute(
                update(Artist).where(Artist.id == artist_id).values(name=new_name)
            )
            await sync_after_artist_change(session, artist_id)

    await asyncio.gather(
        _worker(a1.id, "Gamma Updated"),
        _worker(a2.id, "Delta Updated"),
    )

    async with session_factory() as verify_session:
        assert await _tsquery_matches_artist(verify_session, a1.id, "gamma & updated")
        assert await _tsquery_matches_track(verify_session, t1.id, "gamma & updated")
        assert await _tsquery_matches_artist(verify_session, a2.id, "delta & updated")
        assert await _tsquery_matches_track(verify_session, t2.id, "delta & updated")


async def test_seed_and_reindex_cli_populate_vectors(db_session: AsyncSession) -> None:
    await seed_catalog(db_session, verify_media=False)

    assert await _tsquery_matches_artist(db_session, _id("artist:mira"), "mira & solis")
    assert await _tsquery_matches_album(
        db_session, _id("album:neon-horizons"), "neon & horizons & mira"
    )
    assert await _tsquery_matches_track(
        db_session, _id("track:2"), "signal & drift & kaelen & electronic"
    )

    # Simulate stale/empty vectors and verify batched reindex restores them.
    await db_session.execute(
        update(Track).values(search_vector=text("''::tsvector"), updated_at=Track.updated_at)
    )
    assert not await _tsquery_matches_track(db_session, _id("track:2"), "signal")

    artists_n, albums_n, tracks_n = await reindex_all_search_vectors(db_session, batch_size=2)
    assert artists_n == 4
    assert albums_n == 4
    assert tracks_n == 10
    assert await _tsquery_matches_track(
        db_session, _id("track:2"), "signal & drift & kaelen & electronic"
    )

    with pytest.raises(ValueError, match="batch_size"):
        await reindex_all_search_vectors(db_session, batch_size=0)


async def test_genre_rename_updates_associated_tracks_only_and_supports_empty_and_rollback(
    db_session: AsyncSession,
) -> None:
    ids = await _create_sample_catalog(db_session)
    second_track = Track(title="Ambient Drift", album_id=ids["album_id"], status="draft")
    unrelated_track = Track(title="Unrelated Acoustic", album_id=ids["album_id"], status="draft")
    empty_genre = Genre(name="Unused Genre", slug=f"unused-{uuid.uuid4().hex[:8]}")
    db_session.add_all([second_track, unrelated_track, empty_genre])
    await db_session.flush()

    db_session.add(TrackGenre(track_id=second_track.id, genre_id=ids["genre_id"]))
    second_track_id = second_track.id
    unrelated_track_id = unrelated_track.id
    empty_genre_id = empty_genre.id

    await recompute_tracks_search_vectors(
        db_session, [ids["track_id"], second_track_id, unrelated_track_id]
    )
    await db_session.commit()

    # Empty genre returns 0 cleanly without affecting any track.
    assert await sync_after_genre_change(db_session, empty_genre_id) == 0

    unrelated_before = (
        await db_session.execute(
            select(cast(Track.search_vector, Text)).where(Track.id == unrelated_track_id)
        )
    ).scalar_one()

    # Rename genre and sync -> updates both associated tracks, leaves unrelated track untouched.
    await db_session.execute(
        update(Genre).where(Genre.id == ids["genre_id"]).values(name="Synthwave")
    )
    updated_count = await sync_after_genre_change(db_session, ids["genre_id"])
    assert updated_count == 2
    await db_session.commit()

    assert await _tsquery_matches_track(db_session, ids["track_id"], "synthwave")
    assert await _tsquery_matches_track(db_session, second_track_id, "synthwave")
    assert not await _tsquery_matches_track(db_session, ids["track_id"], "electronic")
    assert not await _tsquery_matches_track(db_session, second_track_id, "electronic")
    assert not await _tsquery_matches_track(db_session, unrelated_track_id, "synthwave")

    unrelated_after = (
        await db_session.execute(
            select(cast(Track.search_vector, Text)).where(Track.id == unrelated_track_id)
        )
    ).scalar_one()
    assert unrelated_after == unrelated_before

    # Transaction rollback reverts both the genre rename and the affected track vectors.
    await db_session.execute(
        update(Genre).where(Genre.id == ids["genre_id"]).values(name="Vaporwave")
    )
    assert await sync_after_genre_change(db_session, ids["genre_id"]) == 2
    assert await _tsquery_matches_track(db_session, ids["track_id"], "vaporwave")

    await db_session.rollback()

    genre_name = (
        await db_session.execute(select(Genre.name).where(Genre.id == ids["genre_id"]))
    ).scalar_one()
    assert genre_name == "Synthwave"
    assert not await _tsquery_matches_track(db_session, ids["track_id"], "vaporwave")
    assert not await _tsquery_matches_track(db_session, second_track_id, "vaporwave")
    assert await _tsquery_matches_track(db_session, ids["track_id"], "synthwave")
    assert await _tsquery_matches_track(db_session, second_track_id, "synthwave")
