import os
import uuid
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from alembic import command
from tests.conftest import get_test_database_url

BACKEND_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_TABLES = {
    "users",
    "sessions",
    "artists",
    "albums",
    "album_artists",
    "tracks",
    "track_artists",
    "genres",
    "track_genres",
    "playlists",
    "playlist_tracks",
    "liked_tracks",
    "play_events",
}
M5_TABLES = {
    "playlists",
    "playlist_tracks",
    "liked_tracks",
    "play_events",
}
EXPECTED_SEARCH_INDEXES: dict[str, set[str]] = {
    "artists": {"ix_artists_search_vector", "ix_artists_name_lower_prefix"},
    "albums": {"ix_albums_search_vector", "ix_albums_title_lower_prefix"},
    "tracks": {"ix_tracks_search_vector", "ix_tracks_title_lower_prefix"},
}
EXPECTED_M5_INDEXES: dict[str, set[str]] = {
    "playlists": {"ix_playlists_owner_id_updated_at"},
    "playlist_tracks": {"ix_playlist_tracks_track_id"},
    "liked_tracks": {"ix_liked_tracks_user_id_created_at", "ix_liked_tracks_track_id"},
    "play_events": {
        "ix_play_events_user_id_created_at",
        "ix_play_events_user_id_track_id_created_at",
        "ix_play_events_created_at",
    },
}
EXPECTED_M5_CHECK_CONSTRAINTS: dict[str, set[str]] = {
    "playlists": {"ck_playlists_name_nonempty", "ck_playlists_visibility_valid"},
    "playlist_tracks": {"ck_playlist_tracks_position_non_negative"},
    "play_events": {
        "ck_play_events_idempotency_key_nonempty",
        "ck_play_events_played_ms_non_negative",
    },
}
EXPECTED_M5_UNIQUE_CONSTRAINTS: dict[str, set[str]] = {
    "playlist_tracks": {"uq_playlist_tracks_playlist_id_position"},
    "play_events": {"uq_play_events_user_id_idempotency_key"},
}
EXPECTED_M5_PRIMARY_KEYS: dict[str, list[str]] = {
    "playlists": ["id"],
    "playlist_tracks": ["playlist_id", "track_id"],
    "liked_tracks": ["user_id", "track_id"],
    "play_events": ["id"],
}
EXPECTED_M5_FOREIGN_KEYS: dict[str, set[tuple[tuple[str, ...], str, str | None]]] = {
    "playlists": {(("owner_id",), "users", "CASCADE")},
    "playlist_tracks": {
        (("playlist_id",), "playlists", "CASCADE"),
        (("track_id",), "tracks", "CASCADE"),
        (("added_by",), "users", "SET NULL"),
    },
    "liked_tracks": {
        (("user_id",), "users", "CASCADE"),
        (("track_id",), "tracks", "CASCADE"),
    },
    "play_events": {
        (("user_id",), "users", "CASCADE"),
        (("track_id",), "tracks", "CASCADE"),
    },
}


def _assert_m5_schema(inspector: object) -> None:
    from sqlalchemy.engine.reflection import Inspector

    assert isinstance(inspector, Inspector)

    for table_name, expected_indexes in EXPECTED_M5_INDEXES.items():
        index_names = {idx["name"] for idx in inspector.get_indexes(table_name)}
        assert expected_indexes.issubset(index_names)

    for table_name, expected_checks in EXPECTED_M5_CHECK_CONSTRAINTS.items():
        check_names = {ck["name"] for ck in inspector.get_check_constraints(table_name)}
        assert expected_checks.issubset(check_names)

    for table_name, expected_uniques in EXPECTED_M5_UNIQUE_CONSTRAINTS.items():
        unique_names = {uq["name"] for uq in inspector.get_unique_constraints(table_name)}
        assert expected_uniques.issubset(unique_names)

    for table_name, expected_pk in EXPECTED_M5_PRIMARY_KEYS.items():
        pk_constraint = inspector.get_pk_constraint(table_name)
        assert pk_constraint["constrained_columns"] == expected_pk

    for table_name, expected_fks in EXPECTED_M5_FOREIGN_KEYS.items():
        actual_fks = {
            (
                tuple(fk["constrained_columns"]),
                fk["referred_table"],
                fk.get("options", {}).get("ondelete"),
            )
            for fk in inspector.get_foreign_keys(table_name)
        }
        assert actual_fks == expected_fks

    playlist_cols = {col["name"] for col in inspector.get_columns("playlists")}
    assert "cover_key" not in playlist_cols

    play_event_cols = {col["name"] for col in inspector.get_columns("play_events")}
    assert "ended_at" not in play_event_cols


def test_alembic_upgrade_and_downgrade_from_empty_db(monkeypatch: pytest.MonkeyPatch) -> None:
    test_url = get_test_database_url()
    monkeypatch.setenv("DATABASE_URL", test_url)

    from app.core.config import get_settings

    get_settings.cache_clear()

    # Reset tuneflow_test to completely empty before running Alembic from scratch.
    sync_engine = create_engine(test_url)
    with sync_engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))

    try:
        # Exercise full linear chain: base -> 0001 -> 0002 -> 0003 -> 0004
        for rev in ("0001", "0002", "0003", "0004"):
            command.upgrade(alembic_cfg, rev)

        inspector = inspect(sync_engine)
        tables_after_upgrade = set(inspector.get_table_names())
        assert EXPECTED_TABLES.issubset(tables_after_upgrade)

        for table_name, expected_indexes in EXPECTED_SEARCH_INDEXES.items():
            cols = {col["name"]: col for col in inspector.get_columns(table_name)}
            assert "search_vector" in cols
            assert cols["search_vector"]["nullable"] is False
            indexes = {idx["name"]: idx for idx in inspector.get_indexes(table_name)}
            assert expected_indexes.issubset(set(indexes.keys()))
            gin_idx = indexes[f"ix_{table_name}_search_vector"]
            assert gin_idx.get("dialect_options", {}).get("postgresql_using") == "gin"

        _assert_m5_schema(inspector)

        # Verify clean step downgrade 0004 -> 0003 and re-upgrade to 0004
        command.downgrade(alembic_cfg, "0003")
        tables_at_0003 = set(inspect(sync_engine).get_table_names())
        assert M5_TABLES.isdisjoint(tables_at_0003)
        command.upgrade(alembic_cfg, "0004")
        _assert_m5_schema(inspect(sync_engine))

        command.downgrade(alembic_cfg, "base")
        tables_after_downgrade = set(inspect(sync_engine).get_table_names())
        assert EXPECTED_TABLES.isdisjoint(tables_after_downgrade)

        command.upgrade(alembic_cfg, "0004")
        inspector_reup = inspect(sync_engine)
        tables_reupgraded = set(inspector_reup.get_table_names())
        assert EXPECTED_TABLES.issubset(tables_reupgraded)
        for table_name, expected_indexes in EXPECTED_SEARCH_INDEXES.items():
            index_names = {idx["name"] for idx in inspector_reup.get_indexes(table_name)}
            assert expected_indexes.issubset(index_names)
        _assert_m5_schema(inspector_reup)
    finally:
        sync_engine.dispose()
        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)


def test_alembic_0002_backfills_existing_rows_on_upgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_url = get_test_database_url()
    monkeypatch.setenv("DATABASE_URL", test_url)

    from app.core.config import get_settings

    get_settings.cache_clear()

    sync_engine = create_engine(test_url)
    with sync_engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")

    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))

    try:
        command.upgrade(alembic_cfg, "0001")
        artist_id = uuid.uuid4()
        album_id = uuid.uuid4()
        track_id = uuid.uuid4()
        genre_id = uuid.uuid4()

        with sync_engine.begin() as conn:
            conn.execute(
                text("INSERT INTO artists (id, name, bio) VALUES (:id, :name, :bio)"),
                {"id": artist_id, "name": "Solstice Echo", "bio": "Warm analog synth"},
            )
            conn.execute(
                text("INSERT INTO albums (id, title, album_type) VALUES (:id, :title, 'album')"),
                {"id": album_id, "title": "Solar Drift"},
            )
            conn.execute(
                text(
                    "INSERT INTO album_artists (album_id, artist_id, artist_order, credit_role) "
                    "VALUES (:album_id, :artist_id, 0, 'primary')"
                ),
                {"album_id": album_id, "artist_id": artist_id},
            )
            conn.execute(
                text(
                    "INSERT INTO tracks (id, title, album_id, status) "
                    "VALUES (:id, :title, :album_id, 'draft')"
                ),
                {"id": track_id, "title": "Horizon Pulse", "album_id": album_id},
            )
            conn.execute(
                text("INSERT INTO genres (id, name, slug) VALUES (:id, :name, :slug)"),
                {"id": genre_id, "name": "Synthwave", "slug": "synthwave"},
            )
            conn.execute(
                text("INSERT INTO track_genres (track_id, genre_id) VALUES (:tid, :gid)"),
                {"tid": track_id, "gid": genre_id},
            )

        command.upgrade(alembic_cfg, "0002")

        with sync_engine.connect() as conn:
            artist_match = conn.execute(
                text(
                    "SELECT search_vector @@ to_tsquery('simple', 'solstice & analog') "
                    "FROM artists WHERE id = :id"
                ),
                {"id": artist_id},
            ).scalar_one()
            album_match = conn.execute(
                text(
                    "SELECT search_vector @@ to_tsquery('simple', 'solar & solstice') "
                    "FROM albums WHERE id = :id"
                ),
                {"id": album_id},
            ).scalar_one()
            track_match = conn.execute(
                text(
                    "SELECT search_vector @@ "
                    "to_tsquery('simple', 'horizon & solar & solstice & synthwave') "
                    "FROM tracks WHERE id = :id"
                ),
                {"id": track_id},
            ).scalar_one()

        assert artist_match is True
        assert album_match is True
        assert track_match is True
    finally:
        sync_engine.dispose()
        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)
