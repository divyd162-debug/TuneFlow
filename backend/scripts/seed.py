import asyncio
import uuid
from datetime import date

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory, engine
from app.models.catalog import (
    Album,
    AlbumArtist,
    Artist,
    Genre,
    Track,
    TrackArtist,
    TrackGenre,
)

SEED_NAMESPACE = uuid.UUID("a3f7d8c2-9b14-4d6e-8c1a-0e5f2b4a1100")


def _id(key: str) -> uuid.UUID:
    return uuid.uuid5(SEED_NAMESPACE, key)


async def seed_catalog(session: AsyncSession) -> None:
    """Populate deterministic, idempotent license-cleared demo catalog data."""
    genres_data = [
        {"id": _id("genre:electronic"), "name": "Electronic", "slug": "electronic"},
        {"id": _id("genre:ambient"), "name": "Ambient", "slug": "ambient"},
        {"id": _id("genre:indie"), "name": "Indie", "slug": "indie"},
        {"id": _id("genre:lofi"), "name": "Lo-Fi", "slug": "lo-fi"},
    ]
    await session.execute(pg_insert(Genre).values(genres_data).on_conflict_do_nothing())

    artists_data = [
        {
            "id": _id("artist:mira"),
            "name": "Mira Solis",
            "bio": "Synthetic textures and nocturnal analog rhythms.",
        },
        {
            "id": _id("artist:kaelen"),
            "name": "Kaelen Vance",
            "bio": "Warm tape loops, ambient piano, and late-night soundscapes.",
        },
        {
            "id": _id("artist:northbound"),
            "name": "Northbound Echo",
            "bio": "Minimalist indie electronics recorded in small rooms.",
        },
        {
            "id": _id("artist:draft"),
            "name": "Draft Studio Collective",
            "bio": "Internal draft artist that must stay hidden from public endpoints.",
        },
    ]
    await session.execute(pg_insert(Artist).values(artists_data).on_conflict_do_nothing())

    albums_data = [
        {
            "id": _id("album:neon-horizons"),
            "title": "Neon Horizons",
            "album_type": "album",
            "release_date": date(2025, 3, 14),
        },
        {
            "id": _id("album:midnight-frequencies"),
            "title": "Midnight Frequencies",
            "album_type": "ep",
            "release_date": date(2025, 7, 22),
        },
        {
            "id": _id("album:quiet-orbit"),
            "title": "Quiet Orbit",
            "album_type": "single",
            "release_date": date(2026, 1, 10),
        },
        {
            "id": _id("album:unreleased-vault"),
            "title": "Unreleased Vault",
            "album_type": "album",
            "release_date": None,
        },
    ]
    await session.execute(pg_insert(Album).values(albums_data).on_conflict_do_nothing())

    album_artists_data = [
        {
            "album_id": _id("album:neon-horizons"),
            "artist_id": _id("artist:mira"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        # Collaborative EP with two credited primary artists
        {
            "album_id": _id("album:midnight-frequencies"),
            "artist_id": _id("artist:mira"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "album_id": _id("album:midnight-frequencies"),
            "artist_id": _id("artist:kaelen"),
            "artist_order": 1,
            "credit_role": "primary",
        },
        {
            "album_id": _id("album:quiet-orbit"),
            "artist_id": _id("artist:northbound"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "album_id": _id("album:unreleased-vault"),
            "artist_id": _id("artist:draft"),
            "artist_order": 0,
            "credit_role": "primary",
        },
    ]
    await session.execute(
        pg_insert(AlbumArtist).values(album_artists_data).on_conflict_do_nothing()
    )

    cc0_url = "https://creativecommons.org/publicdomain/zero/1.0/"
    tracks_data = [
        {
            "id": _id("track:1"),
            "title": "Glass Skyline",
            "album_id": _id("album:neon-horizons"),
            "duration_ms": 214000,
            "track_number": 1,
            "disc_number": 1,
            "audio_key": "demo/glass-skyline.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 5136000,
            "status": "published",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Mira Solis — TuneFlow Demo Catalog (CC0)",
        },
        {
            "id": _id("track:2"),
            "title": "Signal Drift (feat. Kaelen Vance)",
            "album_id": _id("album:neon-horizons"),
            "duration_ms": 198000,
            "track_number": 2,
            "disc_number": 1,
            "audio_key": "demo/signal-drift.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 4752000,
            "status": "published",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Mira Solis & Kaelen Vance — TuneFlow Demo Catalog (CC0)",
        },
        {
            "id": _id("track:3"),
            "title": "Harbor Lights",
            "album_id": _id("album:neon-horizons"),
            "duration_ms": 241000,
            "track_number": 3,
            "disc_number": 1,
            "audio_key": "demo/harbor-lights.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 5784000,
            "status": "published",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Mira Solis — TuneFlow Demo Catalog (CC0)",
        },
        {
            "id": _id("track:4"),
            "title": "Afterglow",
            "album_id": _id("album:neon-horizons"),
            "duration_ms": 185000,
            "track_number": 4,
            "disc_number": 1,
            "audio_key": "demo/afterglow.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 4440000,
            "status": "published",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Mira Solis — TuneFlow Demo Catalog (CC0)",
        },
        {
            "id": _id("track:5"),
            "title": "Tape Static",
            "album_id": _id("album:midnight-frequencies"),
            "duration_ms": 176000,
            "track_number": 1,
            "disc_number": 1,
            "audio_key": "demo/tape-static.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 4224000,
            "status": "published",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Mira Solis & Kaelen Vance — TuneFlow Demo Catalog (CC0)",
        },
        {
            "id": _id("track:6"),
            "title": "Rain on Concrete",
            "album_id": _id("album:midnight-frequencies"),
            "duration_ms": 229000,
            "track_number": 2,
            "disc_number": 1,
            "audio_key": "demo/rain-on-concrete.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 5496000,
            "status": "published",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Kaelen Vance & Mira Solis — TuneFlow Demo Catalog (CC0)",
        },
        {
            "id": _id("track:7"),
            "title": "Static Bloom",
            "album_id": _id("album:midnight-frequencies"),
            "duration_ms": 203000,
            "track_number": 3,
            "disc_number": 1,
            "audio_key": "demo/static-bloom.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 4872000,
            "status": "published",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Mira Solis & Kaelen Vance — TuneFlow Demo Catalog (CC0)",
        },
        {
            "id": _id("track:8"),
            "title": "Quiet Orbit",
            "album_id": _id("album:quiet-orbit"),
            "duration_ms": 205000,
            "track_number": 1,
            "disc_number": 1,
            "audio_key": "demo/quiet-orbit.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 4920000,
            "status": "published",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Northbound Echo — TuneFlow Demo Catalog (CC0)",
        },
        {
            "id": _id("track:9-archived"),
            "title": "Quiet Orbit (Archived Demo)",
            "album_id": _id("album:quiet-orbit"),
            "duration_ms": 120000,
            "track_number": 2,
            "disc_number": 1,
            "audio_key": "demo/quiet-orbit-archived.mp3",
            "content_type": "audio/mpeg",
            "size_bytes": 2880000,
            "status": "archived",
            "license_name": "CC0 1.0 Universal",
            "license_url": cc0_url,
            "attribution": "Northbound Echo — Archived",
        },
        {
            "id": _id("track:10-draft"),
            "title": "Unreleased Sketch",
            "album_id": _id("album:unreleased-vault"),
            "duration_ms": None,
            "track_number": 1,
            "disc_number": 1,
            "audio_key": None,
            "content_type": None,
            "size_bytes": None,
            "status": "draft",
            "license_name": None,
            "license_url": None,
            "attribution": None,
        },
    ]
    await session.execute(pg_insert(Track).values(tracks_data).on_conflict_do_nothing())

    track_artists_data = [
        {
            "track_id": _id("track:1"),
            "artist_id": _id("artist:mira"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:2"),
            "artist_id": _id("artist:mira"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:2"),
            "artist_id": _id("artist:kaelen"),
            "artist_order": 1,
            "credit_role": "featured",
        },
        {
            "track_id": _id("track:3"),
            "artist_id": _id("artist:mira"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:4"),
            "artist_id": _id("artist:mira"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:5"),
            "artist_id": _id("artist:mira"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:5"),
            "artist_id": _id("artist:kaelen"),
            "artist_order": 1,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:6"),
            "artist_id": _id("artist:kaelen"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:6"),
            "artist_id": _id("artist:mira"),
            "artist_order": 1,
            "credit_role": "featured",
        },
        {
            "track_id": _id("track:7"),
            "artist_id": _id("artist:mira"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:7"),
            "artist_id": _id("artist:kaelen"),
            "artist_order": 1,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:8"),
            "artist_id": _id("artist:northbound"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:9-archived"),
            "artist_id": _id("artist:northbound"),
            "artist_order": 0,
            "credit_role": "primary",
        },
        {
            "track_id": _id("track:10-draft"),
            "artist_id": _id("artist:draft"),
            "artist_order": 0,
            "credit_role": "primary",
        },
    ]
    await session.execute(
        pg_insert(TrackArtist).values(track_artists_data).on_conflict_do_nothing()
    )

    track_genres_data = [
        {"track_id": _id("track:1"), "genre_id": _id("genre:electronic")},
        {"track_id": _id("track:2"), "genre_id": _id("genre:electronic")},
        {"track_id": _id("track:3"), "genre_id": _id("genre:ambient")},
        {"track_id": _id("track:4"), "genre_id": _id("genre:electronic")},
        {"track_id": _id("track:5"), "genre_id": _id("genre:lofi")},
        {"track_id": _id("track:6"), "genre_id": _id("genre:ambient")},
        {"track_id": _id("track:7"), "genre_id": _id("genre:lofi")},
        {"track_id": _id("track:8"), "genre_id": _id("genre:indie")},
    ]
    await session.execute(pg_insert(TrackGenre).values(track_genres_data).on_conflict_do_nothing())
    await session.commit()


async def main() -> None:
    async with async_session_factory() as session:
        await seed_catalog(session)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
