import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models.catalog import Album, Track
from app.models.library import LikedTrack
from app.models.playback import PlayEvent
from app.models.playlist import Playlist, PlaylistTrack
from app.models.user import User


async def _create_user(db_session: AsyncSession, label: str = "listener") -> User:
    user = User(
        email=f"{label}-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="argon2-placeholder-hash",
        display_name=f"User {label}",
    )
    db_session.add(user)
    await db_session.flush()
    return user


async def _create_published_track(db_session: AsyncSession, label: str = "track") -> Track:
    album = Album(title=f"Album {label}", album_type="album")
    db_session.add(album)
    await db_session.flush()

    track = Track(
        title=f"Track {label}",
        album_id=album.id,
        duration_ms=180_000,
        size_bytes=4_096_000,
        audio_key=f"demo/{uuid.uuid4()}.mp3",
        license_name="CC0",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution="TuneFlow Demo Artist",
        status="published",
    )
    db_session.add(track)
    await db_session.flush()
    return track


# ---------------------------------------------------------------------------
# playlists
# ---------------------------------------------------------------------------


async def test_playlist_invalid_visibility_rejected(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, "pl-vis")
    await db_session.commit()

    db_session.add(Playlist(owner_id=user.id, name="Valid Name", visibility="unlisted"))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.parametrize("bad_name", ["", "   ", "\t\n "])
async def test_playlist_empty_or_whitespace_name_rejected(
    db_session: AsyncSession,
    bad_name: str,
) -> None:
    user = await _create_user(db_session, "pl-name")
    await db_session.commit()

    db_session.add(Playlist(owner_id=user.id, name=bad_name, visibility="private"))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_playlist_user_deletion_cascades(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, "pl-cascade")
    playlist = Playlist(owner_id=user.id, name="Cascade Playlist", visibility="private")
    db_session.add(playlist)
    await db_session.commit()
    playlist_id = playlist.id

    await db_session.execute(delete(User).where(User.id == user.id))
    await db_session.commit()

    remaining = await db_session.scalar(select(Playlist).where(Playlist.id == playlist_id))
    assert remaining is None


# ---------------------------------------------------------------------------
# playlist_tracks
# ---------------------------------------------------------------------------


async def test_playlist_track_negative_position_rejected(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, "pt-neg")
    track = await _create_published_track(db_session, "pt-neg")
    playlist = Playlist(owner_id=user.id, name="Neg Pos", visibility="private")
    db_session.add(playlist)
    await db_session.commit()

    db_session.add(
        PlaylistTrack(
            playlist_id=playlist.id,
            track_id=track.id,
            position=-1,
            added_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_playlist_track_duplicate_track_rejected(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, "pt-dup-track")
    track = await _create_published_track(db_session, "pt-dup-track")
    playlist = Playlist(owner_id=user.id, name="Dup Track", visibility="private")
    db_session.add(playlist)
    await db_session.flush()
    db_session.add(
        PlaylistTrack(playlist_id=playlist.id, track_id=track.id, position=0, added_by=user.id)
    )
    await db_session.commit()

    db_session.add(
        PlaylistTrack(playlist_id=playlist.id, track_id=track.id, position=1, added_by=user.id)
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_playlist_track_duplicate_position_rejected(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, "pt-dup-pos")
    track_a = await _create_published_track(db_session, "pt-dup-pos-a")
    track_b = await _create_published_track(db_session, "pt-dup-pos-b")
    playlist = Playlist(owner_id=user.id, name="Dup Pos", visibility="private")
    db_session.add(playlist)
    await db_session.flush()
    db_session.add(
        PlaylistTrack(playlist_id=playlist.id, track_id=track_a.id, position=0, added_by=user.id)
    )
    await db_session.commit()

    db_session.add(
        PlaylistTrack(playlist_id=playlist.id, track_id=track_b.id, position=0, added_by=user.id)
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_playlist_track_cascades_and_added_by_set_null(db_session: AsyncSession) -> None:
    owner = await _create_user(db_session, "pt-owner")
    contributor = await _create_user(db_session, "pt-contrib")
    track_a = await _create_published_track(db_session, "pt-cas-a")
    track_b = await _create_published_track(db_session, "pt-cas-b")

    playlist_one = Playlist(owner_id=owner.id, name="Cascade One", visibility="private")
    playlist_two = Playlist(owner_id=owner.id, name="Cascade Two", visibility="public")
    db_session.add_all([playlist_one, playlist_two])
    await db_session.flush()

    db_session.add_all(
        [
            PlaylistTrack(
                playlist_id=playlist_one.id,
                track_id=track_a.id,
                position=0,
                added_by=contributor.id,
            ),
            PlaylistTrack(
                playlist_id=playlist_two.id,
                track_id=track_a.id,
                position=0,
                added_by=contributor.id,
            ),
            PlaylistTrack(
                playlist_id=playlist_two.id,
                track_id=track_b.id,
                position=1,
                added_by=owner.id,
            ),
        ]
    )
    await db_session.commit()

    # Deleting contributor sets added_by to NULL while preserving playlist_tracks rows.
    await db_session.execute(delete(User).where(User.id == contributor.id))
    await db_session.commit()

    row_after_user_delete = await db_session.scalar(
        select(PlaylistTrack).where(
            PlaylistTrack.playlist_id == playlist_two.id,
            PlaylistTrack.track_id == track_a.id,
        )
    )
    assert row_after_user_delete is not None
    assert row_after_user_delete.added_by is None

    # Deleting track_a cascades across remaining playlist_tracks referencing track_a.
    await db_session.execute(delete(Track).where(Track.id == track_a.id))
    await db_session.commit()

    deleted_track_rows = (
        await db_session.scalars(select(PlaylistTrack).where(PlaylistTrack.track_id == track_a.id))
    ).all()
    assert deleted_track_rows == []

    # Deleting playlist_two cascades to remaining track_b row.
    await db_session.execute(delete(Playlist).where(Playlist.id == playlist_two.id))
    await db_session.commit()

    deleted_playlist_rows = (
        await db_session.scalars(
            select(PlaylistTrack).where(PlaylistTrack.playlist_id == playlist_two.id)
        )
    ).all()
    assert deleted_playlist_rows == []


# ---------------------------------------------------------------------------
# liked_tracks
# ---------------------------------------------------------------------------


async def test_liked_track_duplicate_rejected(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, "lk-dup")
    track = await _create_published_track(db_session, "lk-dup")
    db_session.add(LikedTrack(user_id=user.id, track_id=track.id))
    await db_session.commit()

    db_session.add(LikedTrack(user_id=user.id, track_id=track.id))
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_liked_track_user_and_track_deletion_cascades(db_session: AsyncSession) -> None:
    user_a = await _create_user(db_session, "lk-a")
    user_b = await _create_user(db_session, "lk-b")
    track_a = await _create_published_track(db_session, "lk-ta")
    track_b = await _create_published_track(db_session, "lk-tb")

    db_session.add_all(
        [
            LikedTrack(user_id=user_a.id, track_id=track_a.id),
            LikedTrack(user_id=user_b.id, track_id=track_a.id),
            LikedTrack(user_id=user_b.id, track_id=track_b.id),
        ]
    )
    await db_session.commit()

    await db_session.execute(delete(User).where(User.id == user_a.id))
    await db_session.commit()
    assert (
        await db_session.scalar(select(LikedTrack).where(LikedTrack.user_id == user_a.id)) is None
    )
    assert (
        await db_session.scalar(
            select(LikedTrack).where(
                LikedTrack.user_id == user_b.id,
                LikedTrack.track_id == track_a.id,
            )
        )
        is not None
    )

    await db_session.execute(delete(Track).where(Track.id == track_a.id))
    await db_session.commit()
    assert (
        await db_session.scalar(select(LikedTrack).where(LikedTrack.track_id == track_a.id)) is None
    )
    assert (
        await db_session.scalar(
            select(LikedTrack).where(
                LikedTrack.user_id == user_b.id,
                LikedTrack.track_id == track_b.id,
            )
        )
        is not None
    )


# ---------------------------------------------------------------------------
# play_events
# ---------------------------------------------------------------------------


async def test_play_event_negative_played_ms_rejected(db_session: AsyncSession) -> None:
    user = await _create_user(db_session, "pe-neg")
    track = await _create_published_track(db_session, "pe-neg")
    await db_session.commit()

    db_session.add(
        PlayEvent(
            user_id=user.id,
            track_id=track.id,
            idempotency_key=str(uuid.uuid4()),
            started_at=datetime.now(UTC),
            played_ms=-1,
            source="player",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


@pytest.mark.parametrize("bad_key", ["", "   "])
async def test_play_event_empty_idempotency_key_rejected(
    db_session: AsyncSession,
    bad_key: str,
) -> None:
    user = await _create_user(db_session, "pe-key")
    track = await _create_published_track(db_session, "pe-key")
    await db_session.commit()

    db_session.add(
        PlayEvent(
            user_id=user.id,
            track_id=track.id,
            idempotency_key=bad_key,
            started_at=datetime.now(UTC),
            played_ms=30_000,
            source="player",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_play_event_idempotency_per_user_and_cross_user_isolation(
    db_session: AsyncSession,
) -> None:
    user_a = await _create_user(db_session, "pe-a")
    user_b = await _create_user(db_session, "pe-b")
    track = await _create_published_track(db_session, "pe-iso")
    shared_key = str(uuid.uuid4())
    started = datetime.now(UTC)

    event_a = PlayEvent(
        user_id=user_a.id,
        track_id=track.id,
        idempotency_key=shared_key,
        started_at=started,
        played_ms=30_000,
        source="album",
    )
    event_b = PlayEvent(
        user_id=user_b.id,
        track_id=track.id,
        idempotency_key=shared_key,
        started_at=started,
        played_ms=30_000,
        source="album",
    )
    db_session.add_all([event_a, event_b])
    await db_session.commit()

    # Server default created_at must be populated automatically.
    await db_session.refresh(event_a)
    assert event_a.created_at is not None
    assert event_a.created_at.tzinfo is not None

    # Duplicate (user_id, idempotency_key) for the same user fails.
    db_session.add(
        PlayEvent(
            user_id=user_a.id,
            track_id=track.id,
            idempotency_key=shared_key,
            started_at=started,
            played_ms=30_000,
            source="album",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
    await db_session.rollback()


async def test_play_event_indexes_and_no_ended_at_column(db_engine: AsyncEngine) -> None:
    async with db_engine.connect() as conn:

        def _inspect_schema(sync_conn: object) -> tuple[set[str], set[str]]:
            from sqlalchemy.engine import Connection

            assert isinstance(sync_conn, Connection)
            inspector = inspect(sync_conn)
            cols = {col["name"] for col in inspector.get_columns("play_events")}
            idxs = {idx["name"] for idx in inspector.get_indexes("play_events") if idx["name"]}
            return cols, idxs

        columns, index_names = await conn.run_sync(_inspect_schema)

    assert "ended_at" not in columns
    assert {
        "ix_play_events_user_id_created_at",
        "ix_play_events_user_id_track_id_created_at",
        "ix_play_events_created_at",
    }.issubset(index_names)


async def test_play_event_user_and_track_deletion_cascades(db_session: AsyncSession) -> None:
    user_a = await _create_user(db_session, "pe-cas-a")
    user_b = await _create_user(db_session, "pe-cas-b")
    track_a = await _create_published_track(db_session, "pe-cas-ta")
    track_b = await _create_published_track(db_session, "pe-cas-tb")
    now = datetime.now(UTC)

    db_session.add_all(
        [
            PlayEvent(
                user_id=user_a.id,
                track_id=track_a.id,
                idempotency_key=str(uuid.uuid4()),
                started_at=now,
                played_ms=30_000,
            ),
            PlayEvent(
                user_id=user_b.id,
                track_id=track_a.id,
                idempotency_key=str(uuid.uuid4()),
                started_at=now,
                played_ms=30_000,
            ),
            PlayEvent(
                user_id=user_b.id,
                track_id=track_b.id,
                idempotency_key=str(uuid.uuid4()),
                started_at=now,
                played_ms=30_000,
            ),
        ]
    )
    await db_session.commit()

    await db_session.execute(delete(User).where(User.id == user_a.id))
    await db_session.commit()
    assert await db_session.scalar(select(PlayEvent).where(PlayEvent.user_id == user_a.id)) is None

    await db_session.execute(delete(Track).where(Track.id == track_a.id))
    await db_session.commit()
    assert (
        await db_session.scalar(select(PlayEvent).where(PlayEvent.track_id == track_a.id)) is None
    )
    assert (
        await db_session.scalar(
            select(PlayEvent).where(
                PlayEvent.user_id == user_b.id,
                PlayEvent.track_id == track_b.id,
            )
        )
        is not None
    )
