import uuid

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from scripts.seed import _id, seed_catalog


async def test_seed_is_idempotent_and_public_endpoints_exclude_drafts(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)
    await seed_catalog(db_session, verify_media=False)

    home_resp = await db_client.get("/api/v1/home")
    assert home_resp.status_code == 200
    home = home_resp.json()
    assert len(home["featured_albums"]) == 3
    assert len(home["recent_tracks"]) == 8
    assert len(home["genres"]) == 4
    assert all(album["cover_url"] is None for album in home["featured_albums"])
    assert all(track["artwork_url"] is None for track in home["recent_tracks"])

    tracks_resp = await db_client.get("/api/v1/tracks?page=1&page_size=20")
    assert tracks_resp.status_code == 200
    tracks_body = tracks_resp.json()
    assert tracks_body["total"] == 8
    titles = {item["title"] for item in tracks_body["items"]}
    assert "Unreleased Sketch" not in titles
    assert "Quiet Orbit (Archived Demo)" not in titles

    # Draft and archived track details must return 404.
    assert (await db_client.get(f"/api/v1/tracks/{_id('track:10-draft')}")).status_code == 404
    assert (await db_client.get(f"/api/v1/tracks/{_id('track:9-archived')}")).status_code == 404
    assert (await db_client.get(f"/api/v1/tracks/{uuid.uuid4()}")).status_code == 404

    # Draft-only album and artist must be excluded and return 404.
    albums_resp = await db_client.get("/api/v1/albums")
    assert albums_resp.status_code == 200
    assert albums_resp.json()["total"] == 3
    assert (
        await db_client.get(f"/api/v1/albums/{_id('album:unreleased-vault')}")
    ).status_code == 404

    artists_resp = await db_client.get("/api/v1/artists")
    assert artists_resp.status_code == 200
    assert artists_resp.json()["total"] == 3
    assert (await db_client.get(f"/api/v1/artists/{_id('artist:draft')}")).status_code == 404


async def test_multi_artist_album_and_featured_track_serialization(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    # Collaborative EP has 2 ordered primary artists.
    collab_resp = await db_client.get(f"/api/v1/albums/{_id('album:midnight-frequencies')}")
    assert collab_resp.status_code == 200
    collab = collab_resp.json()
    assert [a["name"] for a in collab["artists"]] == ["Mira Solis", "Kaelen Vance"]
    assert len(collab["tracks"]) == 3

    # Featured track has primary + featured artist in order.
    track_resp = await db_client.get(f"/api/v1/tracks/{_id('track:2')}")
    assert track_resp.status_code == 200
    track = track_resp.json()
    assert [a["name"] for a in track["artists"]] == ["Mira Solis", "Kaelen Vance"]
    assert [a["credit_role"] for a in track["artists"]] == ["primary", "featured"]


async def test_catalog_pagination_and_validation(
    db_session: AsyncSession,
    db_client: httpx.AsyncClient,
) -> None:
    await seed_catalog(db_session, verify_media=False)

    page2 = await db_client.get("/api/v1/tracks?page=2&page_size=5")
    assert page2.status_code == 200
    body = page2.json()
    assert body["page"] == 2
    assert body["page_size"] == 5
    assert body["total"] == 8
    assert len(body["items"]) == 3

    invalid_size = await db_client.get("/api/v1/tracks?page_size=100")
    assert invalid_size.status_code == 422
    assert invalid_size.json()["error"]["code"] == "validation_error"
