import uuid
from datetime import date

import httpx
import pytest
from sqlalchemy import select, text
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
from app.modules.search.indexer import (
    recompute_albums_search_vectors,
    recompute_artists_search_vectors,
    recompute_tracks_search_vectors,
)
from scripts.seed import _id, seed_catalog


async def _add_published_track(
    session: AsyncSession,
    *,
    title: str,
    album: Album,
    track_artists: list[Artist] | None = None,
    genres: list[Genre] | None = None,
) -> Track:
    track = Track(
        title=title,
        album_id=album.id,
        duration_ms=180000,
        size_bytes=4096000,
        audio_key=f"demo/{uuid.uuid4().hex}.mp3",
        license_name="CC0",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution="TuneFlow Test",
        status="published",
    )
    session.add(track)
    await session.flush()

    for order, artist in enumerate(track_artists or []):
        session.add(
            TrackArtist(
                track_id=track.id,
                artist_id=artist.id,
                artist_order=order,
                credit_role="primary",
            )
        )
    for genre in genres or []:
        session.add(TrackGenre(track_id=track.id, genre_id=genre.id))
    await session.flush()
    return track


async def test_exact_and_prefix_matches_and_ranking_on_seeded_catalog(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    # Exact track title match
    res_track = await db_client.get("/api/v1/search?q=Glass+Skyline")
    assert res_track.status_code == 200
    track_body = res_track.json()
    assert track_body["query"] == "Glass Skyline"
    assert track_body["type"] == "all"
    assert track_body["tracks"]["items"][0]["title"] == "Glass Skyline"
    assert track_body["tracks"]["items"][0]["id"] == str(_id("track:1"))

    # Exact album title match
    res_album = await db_client.get("/api/v1/search?q=Neon+Horizons")
    assert res_album.status_code == 200
    assert res_album.json()["albums"]["items"][0]["title"] == "Neon Horizons"

    # Exact artist name match
    res_artist = await db_client.get("/api/v1/search?q=Mira+Solis")
    assert res_artist.status_code == 200
    assert res_artist.json()["artists"]["items"][0]["name"] == "Mira Solis"

    # Prefix matches
    res_prefix_track = await db_client.get("/api/v1/search?q=harb")
    assert res_prefix_track.status_code == 200
    assert res_prefix_track.json()["tracks"]["items"][0]["title"] == "Harbor Lights"

    res_prefix_artist = await db_client.get("/api/v1/search?q=mir")
    assert res_prefix_artist.status_code == 200
    assert res_prefix_artist.json()["artists"]["items"][0]["name"] == "Mira Solis"


async def test_four_tier_ranking_exact_gt_prefix_gt_metadata_gt_general_fts(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    artist_exact = Artist(name="Lantern", bio="Field recordings")
    artist_prefix = Artist(name="Lantern Bearer", bio="Synthesizers")
    artist_bio = Artist(name="Velvet Echo", bio="Plays antique lantern chimes")
    artist_other = Artist(name="Soren Vale", bio="Minimalist strings")
    db_session.add_all([artist_exact, artist_prefix, artist_bio, artist_other])
    await db_session.flush()

    album_exact = Album(title="Lantern", album_type="album", release_date=date(2024, 1, 1))
    album_prefix = Album(title="Lantern Glow", album_type="album", release_date=date(2025, 1, 1))
    album_meta = Album(title="Night Harbor", album_type="album", release_date=date(2026, 1, 1))
    album_general = Album(
        title="Crimson Lantern", album_type="album", release_date=date(2026, 2, 1)
    )
    album_plain = Album(title="Silver Horizon", album_type="album", release_date=date(2026, 3, 1))
    db_session.add_all([album_exact, album_prefix, album_meta, album_general, album_plain])
    await db_session.flush()

    db_session.add_all(
        [
            AlbumArtist(
                album_id=album_exact.id,
                artist_id=artist_other.id,
                artist_order=0,
                credit_role="primary",
            ),
            AlbumArtist(
                album_id=album_prefix.id,
                artist_id=artist_other.id,
                artist_order=0,
                credit_role="primary",
            ),
            AlbumArtist(
                album_id=album_meta.id,
                artist_id=artist_exact.id,
                artist_order=0,
                credit_role="primary",
            ),
            AlbumArtist(
                album_id=album_general.id,
                artist_id=artist_other.id,
                artist_order=0,
                credit_role="primary",
            ),
            AlbumArtist(
                album_id=album_plain.id,
                artist_id=artist_other.id,
                artist_order=0,
                credit_role="primary",
            ),
        ]
    )

    track_exact = await _add_published_track(
        db_session, title="Lantern", album=album_exact, track_artists=[artist_other]
    )
    track_prefix = await _add_published_track(
        db_session, title="Lantern Light", album=album_prefix, track_artists=[artist_other]
    )
    track_meta_artist = await _add_published_track(
        db_session, title="Harbor Walk", album=album_meta, track_artists=[artist_exact]
    )
    # Track credited to artist_other, but album title/album artist has "Lantern" (album_meta)
    track_meta_album = await _add_published_track(
        db_session, title="Quiet Shore", album=album_exact, track_artists=[artist_other]
    )
    # Non-prefix title word match ("Blue Lantern") on plain album -> Tier 1 general FTS
    track_general_fts = await _add_published_track(
        db_session, title="Blue Lantern", album=album_plain, track_artists=[artist_other]
    )
    # Give album_general, artist_prefix, and artist_bio >= 1 published track for public visibility
    track_crimson = await _add_published_track(
        db_session, title="Crimson Sky", album=album_general, track_artists=[artist_other]
    )
    track_dawn = await _add_published_track(
        db_session, title="Dawn Signal", album=album_plain, track_artists=[artist_prefix]
    )
    await _add_published_track(
        db_session, title="Amber Song", album=album_plain, track_artists=[artist_bio]
    )

    await recompute_artists_search_vectors(
        db_session, [artist_exact.id, artist_prefix.id, artist_bio.id, artist_other.id]
    )
    await recompute_albums_search_vectors(
        db_session,
        [album_exact.id, album_prefix.id, album_meta.id, album_general.id, album_plain.id],
    )
    all_track_ids = list((await db_session.execute(select(Track.id))).scalars().all())
    await recompute_tracks_search_vectors(db_session, all_track_ids)
    await db_session.commit()

    res = await db_client.get("/api/v1/search?q=lantern&page_size=20")
    assert res.status_code == 200
    body = res.json()

    # Tracks: Tier 4 exact > Tier 3 prefix > Tier 2 metadata (B+C > B > C) > Tier 1 general FTS
    track_ids = [item["id"] for item in body["tracks"]["items"]]
    assert track_ids[0] == str(track_exact.id)
    assert track_ids[1] == str(track_prefix.id)
    assert track_ids[2] == str(track_meta_artist.id)
    assert track_ids[3] == str(track_dawn.id)
    assert set(track_ids[4:6]) == {str(track_meta_album.id), str(track_crimson.id)}
    assert track_ids[6] == str(track_general_fts.id)

    # Albums: Tier 4 exact > Tier 3 prefix > Tier 2 album_artists > Tier 1 general FTS
    album_ids = [item["id"] for item in body["albums"]["items"]]
    assert album_ids == [
        str(album_exact.id),
        str(album_prefix.id),
        str(album_meta.id),
        str(album_general.id),
    ]

    # Artists: Tier 4 exact > Tier 3 prefix > Tier 1 bio general FTS
    artist_ids = [item["id"] for item in body["artists"]["items"]]
    assert artist_ids == [
        str(artist_exact.id),
        str(artist_prefix.id),
        str(artist_bio.id),
    ]


async def test_metadata_searches_by_credits_album_genre_and_bio(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    # Track search via track-level artist credit ("Kaelen Vance") & album search via album_artists
    kaelen_res = await db_client.get("/api/v1/search?q=Kaelen+Vance")
    assert kaelen_res.status_code == 200
    kaelen_data = kaelen_res.json()
    kaelen_track_titles = {item["title"] for item in kaelen_data["tracks"]["items"]}
    assert "Signal Drift (feat. Kaelen Vance)" in kaelen_track_titles
    assert "Rain on Concrete" in kaelen_track_titles
    assert {item["title"] for item in kaelen_data["albums"]["items"]} == {"Midnight Frequencies"}

    # Track search via album title ("Neon Horizons")
    album_res = await db_client.get("/api/v1/search?q=Neon+Horizons&type=tracks")
    assert album_res.status_code == 200
    assert {item["title"] for item in album_res.json()["tracks"]["items"]} == {
        "Glass Skyline",
        "Signal Drift (feat. Kaelen Vance)",
        "Harbor Lights",
        "Afterglow",
    }

    # Track search via genre name ("Electronic", "Lo-Fi")
    genre_res = await db_client.get("/api/v1/search?q=Electronic&type=tracks")
    assert genre_res.status_code == 200
    assert {item["title"] for item in genre_res.json()["tracks"]["items"]} == {
        "Glass Skyline",
        "Signal Drift (feat. Kaelen Vance)",
        "Afterglow",
    }

    lofi_res = await db_client.get("/api/v1/search?q=Lo-Fi&type=tracks")
    assert lofi_res.status_code == 200
    assert {item["title"] for item in lofi_res.json()["tracks"]["items"]} == {
        "Tape Static",
        "Static Bloom",
    }

    # Artist search via bio ("piano" in Kaelen Vance's bio)
    bio_res = await db_client.get("/api/v1/search?q=piano&type=artists")
    assert bio_res.status_code == 200
    assert [item["name"] for item in bio_res.json()["artists"]["items"]] == ["Kaelen Vance"]

    # Track search via album-level-only artist credit (not credited on track_artists)
    album_only_artist = Artist(name="Zephyr Collective")
    collaborator = Artist(name="Local Soloist")
    shared_album = Album(title="Zephyr Compilation", album_type="album")
    db_session.add_all([album_only_artist, collaborator, shared_album])
    await db_session.flush()
    db_session.add(
        AlbumArtist(
            album_id=shared_album.id,
            artist_id=album_only_artist.id,
            artist_order=0,
            credit_role="compilation",
        )
    )
    guest_track = await _add_published_track(
        db_session, title="Driftwood", album=shared_album, track_artists=[collaborator]
    )
    await recompute_artists_search_vectors(db_session, [album_only_artist.id, collaborator.id])
    await recompute_albums_search_vectors(db_session, [shared_album.id])
    await recompute_tracks_search_vectors(db_session, [guest_track.id])
    await db_session.commit()

    comp_res = await db_client.get("/api/v1/search?q=Zephyr+Collective&type=tracks")
    assert comp_res.status_code == 200
    assert [item["id"] for item in comp_res.json()["tracks"]["items"]] == [str(guest_track.id)]


async def test_empty_whitespace_punctuation_and_adversarial_inputs(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    for q in ("", "   \t\n  ", "!!!___---", "&&& ||| () :*"):
        resp = await db_client.get("/api/v1/search", params={"q": q})
        assert resp.status_code == 200
        body = resp.json()
        assert body["tracks"]["total"] == 0
        assert body["tracks"]["items"] == []
        assert body["albums"]["total"] == 0
        assert body["artists"]["total"] == 0

    adversarial_payloads = [
        "foo:bar",
        "a & (b",
        "(mira | solis)!",
        "'; DROP TABLE tracks; --",
        "1' OR '1'='1",
        "100%_match\\test",
    ]
    for payload in adversarial_payloads:
        resp = await db_client.get("/api/v1/search", params={"q": payload})
        assert resp.status_code == 200

    # Confirm tracks table and seeded rows are untouched after SQL injection payloads.
    count = (await db_session.execute(text("SELECT count(*) FROM tracks"))).scalar_one()
    assert count == 10


async def test_visibility_excludes_draft_and_archived_entities(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    # Draft track ("Unreleased Sketch"), draft album ("Unreleased Vault"), draft artist
    draft_res = await db_client.get("/api/v1/search?q=Unreleased")
    assert draft_res.status_code == 200
    assert draft_res.json()["tracks"]["total"] == 0
    assert draft_res.json()["albums"]["total"] == 0

    draft_artist_res = await db_client.get("/api/v1/search?q=Draft+Studio+Collective")
    assert draft_artist_res.status_code == 200
    assert draft_artist_res.json()["artists"]["total"] == 0
    assert draft_artist_res.json()["albums"]["total"] == 0
    assert draft_artist_res.json()["tracks"]["total"] == 0

    # Archived track ("Quiet Orbit (Archived Demo)") excluded while published "Quiet Orbit" stays
    orbit_res = await db_client.get("/api/v1/search?q=Quiet+Orbit")
    assert orbit_res.status_code == 200
    titles = [item["title"] for item in orbit_res.json()["tracks"]["items"]]
    assert titles == ["Quiet Orbit"]


async def test_pagination_type_filtering_validation_and_stable_ordering(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    # Mira Solis has 7 published tracks in seed.py (tracks 1..7)
    page1_res = await db_client.get("/api/v1/search?q=Mira+Solis&type=tracks&page=1&page_size=3")
    page2_res = await db_client.get("/api/v1/search?q=Mira+Solis&type=tracks&page=2&page_size=3")
    page3_res = await db_client.get("/api/v1/search?q=Mira+Solis&type=tracks&page=3&page_size=3")
    assert page1_res.status_code == 200
    assert page2_res.status_code == 200
    assert page3_res.status_code == 200

    p1 = page1_res.json()
    p2 = page2_res.json()
    p3 = page3_res.json()

    # Type-specific filtering leaves unrequested buckets empty with page=1 and requested page_size
    for payload in (p1, p2, p3):
        assert payload["albums"] == {"items": [], "page": 1, "page_size": 3, "total": 0}
        assert payload["artists"] == {"items": [], "page": 1, "page_size": 3, "total": 0}

    assert p1["tracks"]["total"] == 7
    assert p2["tracks"]["total"] == 7
    assert p3["tracks"]["total"] == 7
    assert p1["tracks"]["page"] == 1
    assert p2["tracks"]["page"] == 2
    assert p3["tracks"]["page"] == 3
    assert len(p1["tracks"]["items"]) == 3
    assert len(p2["tracks"]["items"]) == 3
    assert len(p3["tracks"]["items"]) == 1

    ids_1 = {item["id"] for item in p1["tracks"]["items"]}
    ids_2 = {item["id"] for item in p2["tracks"]["items"]}
    ids_3 = {item["id"] for item in p3["tracks"]["items"]}
    assert ids_1.isdisjoint(ids_2)
    assert ids_2.isdisjoint(ids_3)
    assert ids_1.isdisjoint(ids_3)
    assert len(ids_1 | ids_2 | ids_3) == 7

    # Repeated identical request returns identical ordering
    repeat_res = await db_client.get("/api/v1/search?q=Mira+Solis&type=tracks&page=1&page_size=3")
    assert repeat_res.status_code == 200
    assert [i["id"] for i in repeat_res.json()["tracks"]["items"]] == [
        i["id"] for i in p1["tracks"]["items"]
    ]

    # Out-of-bounds page returns empty items with accurate total
    p99_res = await db_client.get("/api/v1/search?q=Mira+Solis&type=tracks&page=99&page_size=3")
    p99 = p99_res.json()
    assert p99["tracks"]["items"] == []
    assert p99["tracks"]["total"] == 7

    # Validation errors -> 422 error envelope
    for invalid_query in (
        "q=mira&page=0",
        "q=mira&page_size=0",
        "q=mira&page_size=51",
        "q=mira&type=playlists",
        f"q={'a' * 101}",
    ):
        err_resp = await db_client.get(f"/api/v1/search?{invalid_query}")
        assert err_resp.status_code == 422, invalid_query
        assert err_resp.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("search_type", ["albums", "artists"])
async def test_type_specific_albums_and_artists_buckets(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
    search_type: str,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    resp = await db_client.get(f"/api/v1/search?q=Mira&type={search_type}&page=1&page_size=5")
    assert resp.status_code == 200
    body = resp.json()
    assert body["tracks"] == {"items": [], "page": 1, "page_size": 5, "total": 0}
    if search_type == "albums":
        assert body["artists"] == {"items": [], "page": 1, "page_size": 5, "total": 0}
        assert body["albums"]["total"] == 2
    else:
        assert body["albums"] == {"items": [], "page": 1, "page_size": 5, "total": 0}
        assert body["artists"]["total"] == 1


async def test_like_wildcards_match_literally_and_search_is_read_only(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    artist = Artist(name="Literal Tester")
    album = Album(title="Wildcard Test", album_type="album")
    db_session.add_all([artist, album])
    await db_session.flush()
    db_session.add(
        AlbumArtist(album_id=album.id, artist_id=artist.id, artist_order=0, credit_role="primary")
    )
    literal_track = await _add_published_track(
        db_session, title="100%x song", album=album, track_artists=[artist]
    )
    underscore_track = await _add_published_track(
        db_session, title="100_x song", album=album, track_artists=[artist]
    )
    decoy_track = await _add_published_track(
        db_session, title="1009x song", album=album, track_artists=[artist]
    )
    await recompute_artists_search_vectors(db_session, [artist.id])
    await recompute_albums_search_vectors(db_session, [album.id])
    await recompute_tracks_search_vectors(
        db_session, [literal_track.id, underscore_track.id, decoy_track.id]
    )
    await db_session.commit()

    before_vectors = (
        await db_session.execute(
            select(Track.id, text("search_vector::text")).order_by(Track.id.asc())
        )
    ).all()

    # Literal '%' and '_' must not act as SQL LIKE wildcards matching "1009x song",
    # and Tier 3 prefix match must rank the literal match first.
    res_pct = await db_client.get("/api/v1/search", params={"q": "100%x", "type": "tracks"})
    assert res_pct.status_code == 200
    pct_ids = [item["id"] for item in res_pct.json()["tracks"]["items"]]
    assert pct_ids == [str(literal_track.id), str(underscore_track.id)]
    assert str(decoy_track.id) not in pct_ids

    res_underscore = await db_client.get("/api/v1/search", params={"q": "100_x", "type": "tracks"})
    assert res_underscore.status_code == 200
    underscore_ids = [item["id"] for item in res_underscore.json()["tracks"]["items"]]
    assert underscore_ids == [str(underscore_track.id), str(literal_track.id)]
    assert str(decoy_track.id) not in underscore_ids

    after_vectors = (
        await db_session.execute(
            select(Track.id, text("search_vector::text")).order_by(Track.id.asc())
        )
    ).all()
    assert after_vectors == before_vectors


async def test_case_insensitivity_unicode_nfkc_and_empty_short_circuit(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    # Case-insensitive & Unicode NFKC fullwidth queries match seeded catalog
    upper_res = await db_client.get("/api/v1/search?q=GLASS+SKYLINE")
    assert upper_res.status_code == 200
    assert upper_res.json()["tracks"]["items"][0]["title"] == "Glass Skyline"

    nfkc_res = await db_client.get("/api/v1/search", params={"q": "Ｍｉｒａ　Ｓｏｌｉｓ"})
    assert nfkc_res.status_code == 200
    assert nfkc_res.json()["artists"]["items"][0]["name"] == "Mira Solis"

    # Non-ASCII accented title + NFKC decomposition
    artist = Artist(name="Café Lumière")
    album = Album(title="Nocturne Étude", album_type="single")
    db_session.add_all([artist, album])
    await db_session.flush()
    db_session.add(
        AlbumArtist(album_id=album.id, artist_id=artist.id, artist_order=0, credit_role="primary")
    )
    track = await _add_published_track(
        db_session, title="Café Lumière", album=album, track_artists=[artist]
    )
    await recompute_artists_search_vectors(db_session, [artist.id])
    await recompute_albums_search_vectors(db_session, [album.id])
    await recompute_tracks_search_vectors(db_session, [track.id])
    await db_session.commit()

    unicode_res = await db_client.get("/api/v1/search", params={"q": "Cafe\u0301"})
    assert unicode_res.status_code == 200
    assert unicode_res.json()["artists"]["items"][0]["id"] == str(artist.id)
    assert unicode_res.json()["tracks"]["items"][0]["id"] == str(track.id)

    # Service-level short-circuit verification: empty/punctuation queries do not invoke repository
    from unittest.mock import AsyncMock

    from app.modules.search.service import SearchService

    mock_repo = AsyncMock()
    service = SearchService(mock_repo)
    empty_resp = await service.search(query="   !!!   ", search_type="all", page=1, page_size=20)
    assert empty_resp.tracks.total == 0
    mock_repo.search_tracks.assert_not_called()
    mock_repo.search_albums.assert_not_called()
    mock_repo.search_artists.assert_not_called()
