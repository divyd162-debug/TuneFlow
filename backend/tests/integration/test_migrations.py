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
}
EXPECTED_SEARCH_INDEXES: dict[str, set[str]] = {
    "artists": {"ix_artists_search_vector", "ix_artists_name_lower_prefix"},
    "albums": {"ix_albums_search_vector", "ix_albums_title_lower_prefix"},
    "tracks": {"ix_tracks_search_vector", "ix_tracks_title_lower_prefix"},
}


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
        command.upgrade(alembic_cfg, "head")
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

        command.downgrade(alembic_cfg, "base")
        tables_after_downgrade = set(inspect(sync_engine).get_table_names())
        assert EXPECTED_TABLES.isdisjoint(tables_after_downgrade)

        command.upgrade(alembic_cfg, "head")
        inspector_reup = inspect(sync_engine)
        tables_reupgraded = set(inspector_reup.get_table_names())
        assert EXPECTED_TABLES.issubset(tables_reupgraded)
        for table_name, expected_indexes in EXPECTED_SEARCH_INDEXES.items():
            index_names = {idx["name"] for idx in inspector_reup.get_indexes(table_name)}
            assert expected_indexes.issubset(index_names)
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
