import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Album, AlbumArtist, Artist, Track


@pytest.mark.parametrize(
    "overrides",
    [
        {"duration_ms": None},
        {"duration_ms": 0},
        {"size_bytes": None},
        {"size_bytes": 0},
        {"audio_key": None},
        {"audio_key": "   "},
        {"license_name": None},
        {"license_name": ""},
        {"license_name": "   "},
        {"license_url": None},
        {"license_url": "   "},
        {"attribution": None},
        {"attribution": ""},
        {"attribution": "   "},
    ],
)
async def test_published_track_rejects_null_or_whitespace_fields(
    db_session: AsyncSession,
    overrides: dict[str, object],
) -> None:
    album = Album(title="Constraint Test Album", album_type="album")
    db_session.add(album)
    await db_session.flush()

    base_fields: dict[str, object] = {
        "title": "Test Track",
        "album_id": album.id,
        "duration_ms": 180000,
        "size_bytes": 4096000,
        "audio_key": "demo/test.mp3",
        "license_name": "CC0",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "attribution": "Test Artist",
        "status": "published",
    }
    base_fields.update(overrides)
    db_session.add(Track(**base_fields))

    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_album_artist_delete_restrict_blocks_deleting_credited_artist(
    db_session: AsyncSession,
) -> None:
    artist = Artist(name="Credited Artist")
    album = Album(title="Collab Album", album_type="album")
    db_session.add_all([artist, album])
    await db_session.flush()

    db_session.add(
        AlbumArtist(album_id=album.id, artist_id=artist.id, artist_order=0, credit_role="primary")
    )
    await db_session.flush()

    with pytest.raises(IntegrityError):
        await db_session.execute(delete(Artist).where(Artist.id == artist.id))
    await db_session.rollback()
