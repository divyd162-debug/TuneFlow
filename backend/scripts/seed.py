import asyncio
import shutil
import uuid
from collections.abc import Callable
from datetime import date
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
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
from app.modules.search.indexer import (
    recompute_albums_search_vectors,
    recompute_artists_search_vectors,
    recompute_tracks_search_vectors,
)
from scripts.generate_demo_audio import DEMO_TRACK_SPECS, verify_mp3_file

SEED_NAMESPACE = uuid.UUID("a3f7d8c2-9b14-4d6e-8c1a-0e5f2b4a1100")

MetadataInspector = Callable[[Path], tuple[int, int]]


def _id(key: str) -> uuid.UUID:
    return uuid.uuid5(SEED_NAMESPACE, key)


def verify_demo_media_files(
    media_root: Path,
    metadata_inspector: MetadataInspector | None = None,
) -> dict[str, tuple[int, int]]:
    """Verify every required demo MP3 exists, is non-empty/readable, and extract metadata.

    Returns a mapping of `audio_key -> (duration_ms, size_bytes)`.
    Raises RuntimeError before any database writes if any file is missing or invalid.
    """
    inspector = metadata_inspector
    if inspector is None:
        ffprobe_bin = shutil.which("ffprobe")
        if not ffprobe_bin:
            raise RuntimeError(
                "ffprobe is required to verify demo MP3 metadata before seeding. "
                "Install FFmpeg and run `python -m scripts.generate_demo_audio` first."
            )

        def _ffprobe_inspect(path: Path) -> tuple[int, int]:
            return verify_mp3_file(path, ffprobe_bin)

        inspector = _ffprobe_inspect

    resolved_root = media_root.resolve()
    metadata: dict[str, tuple[int, int]] = {}
    for spec in DEMO_TRACK_SPECS:
        file_path = resolved_root / spec.audio_key
        if not file_path.exists() or not file_path.is_file():
            raise RuntimeError(f"Required demo audio file is missing: {spec.audio_key}")
        with file_path.open("rb") as handle:
            if not handle.read(1):
                raise RuntimeError(f"Required demo audio file is empty: {spec.audio_key}")
        duration_ms, size_bytes = inspector(file_path)
        if duration_ms <= 0 or size_bytes <= 0:
            raise RuntimeError(f"Invalid audio metadata for {spec.audio_key}")
        metadata[spec.audio_key] = (duration_ms, size_bytes)

    return metadata


async def seed_catalog(
    session: AsyncSession,
    *,
    media_root: Path | None = None,
    verify_media: bool = True,
    metadata_inspector: MetadataInspector | None = None,
) -> None:
    """Populate deterministic, idempotent license-cleared demo catalog data."""
    verified_media: dict[str, tuple[int, int]] = {}
    if verify_media:
        root = media_root or Path(get_settings().local_media_root)
        verified_media = verify_demo_media_files(root, metadata_inspector=metadata_inspector)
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
    for track in tracks_data:
        audio_key = track["audio_key"]
        if isinstance(audio_key, str) and audio_key in verified_media:
            duration_ms, size_bytes = verified_media[audio_key]
            track["duration_ms"] = duration_ms
            track["size_bytes"] = size_bytes
            track["content_type"] = "audio/mpeg"

    track_insert = pg_insert(Track).values(tracks_data)
    await session.execute(
        track_insert.on_conflict_do_update(
            index_elements=[Track.id],
            set_={
                "audio_key": track_insert.excluded.audio_key,
                "content_type": track_insert.excluded.content_type,
                "size_bytes": track_insert.excluded.size_bytes,
                "duration_ms": track_insert.excluded.duration_ms,
            },
        )
    )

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

    await recompute_artists_search_vectors(
        session, [item["id"] for item in artists_data if isinstance(item["id"], uuid.UUID)]
    )
    await recompute_albums_search_vectors(
        session, [item["id"] for item in albums_data if isinstance(item["id"], uuid.UUID)]
    )
    await recompute_tracks_search_vectors(
        session, [item["id"] for item in tracks_data if isinstance(item["id"], uuid.UUID)]
    )
    await session.commit()


async def main() -> None:
    async with async_session_factory() as session:
        await seed_catalog(session)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
