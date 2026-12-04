import os
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect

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
        tables_after_upgrade = set(inspect(sync_engine).get_table_names())
        assert EXPECTED_TABLES.issubset(tables_after_upgrade)

        command.downgrade(alembic_cfg, "base")
        tables_after_downgrade = set(inspect(sync_engine).get_table_names())
        assert EXPECTED_TABLES.isdisjoint(tables_after_downgrade)

        command.upgrade(alembic_cfg, "head")
        tables_reupgraded = set(inspect(sync_engine).get_table_names())
        assert EXPECTED_TABLES.issubset(tables_reupgraded)
    finally:
        sync_engine.dispose()
        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)
