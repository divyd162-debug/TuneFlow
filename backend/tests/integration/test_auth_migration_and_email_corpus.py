import ast
import importlib.util
import os
import threading
import uuid
from pathlib import Path
from types import ModuleType

import pytest
from alembic.config import Config
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.modules.auth.schemas import NormalizedEmail
from tests.conftest import get_test_database_url

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_0003_PATH = BACKEND_ROOT / "alembic" / "versions" / "0003_auth_constraints.py"
EMAIL_ADAPTER = TypeAdapter(NormalizedEmail)


def _load_migration_0003() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "migration_0003_auth_constraints", MIGRATION_0003_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0003_is_independently_reproducible_without_app_imports() -> None:
    tree = ast.parse(MIGRATION_0003_PATH.read_text(encoding="utf-8"))
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_roots.add(node.module.split(".")[0])

    assert "app" not in imported_roots
    assert "pydantic" not in imported_roots


def _setup_alembic(monkeypatch: pytest.MonkeyPatch) -> tuple[str, Config]:
    test_url = get_test_database_url()
    monkeypatch.setenv("DATABASE_URL", test_url)

    from app.core.config import get_settings

    get_settings.cache_clear()
    alembic_cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    alembic_cfg.set_main_option("path_separator", "os")
    return test_url, alembic_cfg


def _reset_schema(sync_engine: object) -> None:
    from sqlalchemy import Engine

    assert isinstance(sync_engine, Engine)
    with sync_engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")


def test_0003_adds_constraints_without_redundant_unique_indexes_and_downgrades(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_url, alembic_cfg = _setup_alembic(monkeypatch)
    sync_engine = create_engine(test_url)
    _reset_schema(sync_engine)

    try:
        command.upgrade(alembic_cfg, "0002")
        with sync_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, display_name) "
                    "VALUES (:id, :email, 'hash', :name)"
                ),
                {
                    "id": uuid.uuid4(),
                    "email": "  MixedCase@Example.COM  ",
                    "name": "  Alice Listener  ",
                },
            )

        command.upgrade(alembic_cfg, "0003")

        inspector = inspect(sync_engine)
        checks = {c["name"] for c in inspector.get_check_constraints("users")}
        assert {
            "ck_users_role_valid",
            "ck_users_email_normalized",
            "ck_users_display_name_nonempty",
        }.issubset(checks)

        uniques = [u["name"] for u in inspector.get_unique_constraints("users")]
        indexes = [i["name"] for i in inspector.get_indexes("users")]
        assert "uq_users_email" in uniques
        # No redundant extra email unique index was added alongside uq_users_email
        assert indexes == ["uq_users_email"]

        with sync_engine.connect() as conn:
            row = conn.execute(text("SELECT email, display_name FROM users")).one()
            assert row.email == "mixedcase@example.com"
            assert row.display_name == "Alice Listener"

        command.downgrade(alembic_cfg, "0002")
        checks_after_down = {c["name"] for c in inspect(sync_engine).get_check_constraints("users")}
        assert "ck_users_email_normalized" not in checks_after_down
        assert "ck_users_display_name_nonempty" not in checks_after_down
        assert "uq_users_email" in {
            u["name"] for u in inspect(sync_engine).get_unique_constraints("users")
        }

        # Re-upgrade cleanly from downgraded 0002 state
        command.upgrade(alembic_cfg, "0003")
        checks_after_reup = {c["name"] for c in inspect(sync_engine).get_check_constraints("users")}
        assert "ck_users_email_normalized" in checks_after_reup
        assert "ck_users_display_name_nonempty" in checks_after_reup
    finally:
        sync_engine.dispose()
        from app.core.config import get_settings

        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)


def test_0003_preflight_aborts_on_case_insensitive_email_collisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_url, alembic_cfg = _setup_alembic(monkeypatch)
    sync_engine = create_engine(test_url)
    _reset_schema(sync_engine)

    id1, id2 = uuid.uuid4(), uuid.uuid4()
    try:
        command.upgrade(alembic_cfg, "0002")
        with sync_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, display_name) "
                    "VALUES (:id1, 'Alice@Example.com', 'h1', 'Alice 1'), "
                    "(:id2, '  alice@example.com ', 'h2', 'Alice 2')"
                ),
                {"id1": id1, "id2": id2},
            )

        with pytest.raises(RuntimeError, match="case-insensitive email collision"):
            command.upgrade(alembic_cfg, "0003")

        # Transaction rolled back cleanly: original rows untouched and no new CHECKs added
        with sync_engine.connect() as conn:
            emails = set(conn.execute(text("SELECT email FROM users")).scalars().all())
            assert emails == {"Alice@Example.com", "  alice@example.com "}
        checks = {c["name"] for c in inspect(sync_engine).get_check_constraints("users")}
        assert "ck_users_email_normalized" not in checks
    finally:
        sync_engine.dispose()
        from app.core.config import get_settings

        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)


EMAIL_CORPUS: list[tuple[str, bool, str | None]] = [
    # Accepted canonical & normalizable emails (3-way parity: app, migration 0003, PostgreSQL)
    ("user@example.com", True, "user@example.com"),
    ("  Alice.Bob+tag@Sub.Example.CO.UK  ", True, "alice.bob+tag@sub.example.co.uk"),
    ("user+1@tuneflow.app", True, "user+1@tuneflow.app"),
    ("a_b-c@x-y.io", True, "a_b-c@x-y.io"),
    ("123@example.org", True, "123@example.org"),
    ("u@x.io", True, "u@x.io"),
    (
        "user+tag!#$%&'*+-/=?^_`{|}~@example.com",
        True,
        "user+tag!#$%&'*+-/=?^_`{|}~@example.com",
    ),
    ("user@example.example", True, "user@example.example"),
    ("user@xn--nxasmq6b.com", True, "user@xn--nxasmq6b.com"),
    # Rejected across Pydantic NormalizedEmail, migration 0003 frozen check, and PostgreSQL CHECK
    ("", False, None),
    ("   ", False, None),
    ("alice", False, None),
    ("alice@", False, None),
    ("@example.com", False, None),
    ("alice@nodomain", False, None),
    ("alice@.com", False, None),
    ("alice@example..com", False, None),
    ("alice@example.com.", False, None),
    ("a@b@c.com", False, None),
    ("a b@example.com", False, None),
    ("user\n@example.com", False, None),
    ("user\t@example.com", False, None),
    (".leading@example.com", False, None),
    ("trailing.@example.com", False, None),
    ("two..dots@example.com", False, None),
    ('"quoted"@example.com', False, None),
    ('"a b"@example.com', False, None),
    ("a\\ b@example.com", False, None),
    ("user@-bad.com", False, None),
    ("user@bad-.com", False, None),
    ("user@sub.-bad.com", False, None),
    ("user@sub.bad-.com", False, None),
    ("user@example.c", False, None),
    ("user@123.456", False, None),
    ("user@127.0.0.1", False, None),
    ("user@[127.0.0.1]", False, None),
    ("user@localhost", False, None),
    ("user@example.local", False, None),
    ("user@example.test", False, None),
    ("user@example.invalid", False, None),
    ("user@example.arpa", False, None),
    ("user@example.onion", False, None),
    ("üser@example.com", False, None),
    ("user@exämple.com", False, None),
    ("a" * 65 + "@example.com", False, None),
    ("user@" + "a" * 64 + ".com", False, None),
]

LEGACY_INVALID_CORPUS: list[tuple[str, str, str]] = [
    *((email, "Valid Name", "blank or malformed email") for email, ok, _ in EMAIL_CORPUS if not ok),
    ("valid@example.com", "", "blank display_name"),
    ("valid@example.com", "   \t  ", "blank display_name"),
]


@pytest.mark.parametrize(
    ("bad_email", "bad_display_name", "expected_error_fragment"),
    LEGACY_INVALID_CORPUS,
)
def test_0003_preflight_aborts_on_blank_or_malformed_legacy_values(
    monkeypatch: pytest.MonkeyPatch,
    bad_email: str,
    bad_display_name: str,
    expected_error_fragment: str,
) -> None:
    test_url, alembic_cfg = _setup_alembic(monkeypatch)
    sync_engine = create_engine(test_url)
    _reset_schema(sync_engine)

    bad_id = uuid.uuid4()
    try:
        command.upgrade(alembic_cfg, "0002")
        with sync_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, display_name) "
                    "VALUES (:id, :email, 'hash', :display_name)"
                ),
                {"id": bad_id, "email": bad_email, "display_name": bad_display_name},
            )

        with pytest.raises(RuntimeError) as exc_info:
            command.upgrade(alembic_cfg, "0003")

        assert expected_error_fragment in str(exc_info.value)
        assert str(bad_id) in str(exc_info.value)

        # Rollback left previous 0002 schema, alembic_version, and data completely intact
        with sync_engine.connect() as conn:
            row = conn.execute(text("SELECT email, display_name FROM users")).one()
            assert row.email == bad_email
            assert row.display_name == bad_display_name
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert version == "0002"
        checks = {c["name"] for c in inspect(sync_engine).get_check_constraints("users")}
        assert "ck_users_email_normalized" not in checks
        assert "ck_users_display_name_nonempty" not in checks
    finally:
        sync_engine.dispose()
        from app.core.config import get_settings

        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)


def test_0003_serializes_concurrent_writes_with_share_row_exclusive_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_url, alembic_cfg = _setup_alembic(monkeypatch)
    sync_engine = create_engine(test_url)
    _reset_schema(sync_engine)

    lock_acquired = threading.Event()
    release_writer = threading.Event()
    writer_errors: list[Exception] = []

    try:
        command.upgrade(alembic_cfg, "0002")

        # Hold an overlapping ROW EXCLUSIVE table lock via an open INSERT transaction on `users`.
        def _blocking_writer() -> None:
            try:
                with sync_engine.begin() as conn:
                    conn.execute(
                        text(
                            "INSERT INTO users (id, email, password_hash, display_name) "
                            "VALUES (:id, 'concurrent@example.com', 'hash', 'Concurrent User')"
                        ),
                        {"id": uuid.uuid4()},
                    )
                    lock_acquired.set()
                    release_writer.wait(timeout=10.0)
            except Exception as exc:
                writer_errors.append(exc)

        writer = threading.Thread(target=_blocking_writer, daemon=True)
        writer.start()
        assert lock_acquired.wait(timeout=3.0) is True

        # With lock_timeout='5s' and the writer still holding ROW EXCLUSIVE, 0003 must NOT bypass;
        # once writer commits after 0.3s, 0003 proceeds after lock release and succeeds cleanly.
        release_timer = threading.Timer(0.3, release_writer.set)
        release_timer.start()
        try:
            command.upgrade(alembic_cfg, "0003")
        finally:
            release_timer.cancel()
            release_writer.set()
            writer.join(timeout=3.0)

        assert writer_errors == []
        with sync_engine.connect() as conn:
            emails = conn.execute(text("SELECT email FROM users")).scalars().all()
            assert emails == ["concurrent@example.com"]
    finally:
        sync_engine.dispose()
        from app.core.config import get_settings

        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)


@pytest.mark.parametrize(
    ("raw_email", "expect_accepted", "expected_canonical"),
    EMAIL_CORPUS,
)
def test_email_corpus_parity_between_pydantic_and_postgresql_check(
    monkeypatch: pytest.MonkeyPatch,
    raw_email: str,
    expect_accepted: bool,
    expected_canonical: str | None,
) -> None:
    test_url, alembic_cfg = _setup_alembic(monkeypatch)
    sync_engine = create_engine(test_url)
    _reset_schema(sync_engine)

    migration_0003 = _load_migration_0003()
    try:
        command.upgrade(alembic_cfg, "0003")

        # 1. Check Pydantic NormalizedEmail and frozen migration 0003 validator agree
        if expect_accepted:
            normalized = EMAIL_ADAPTER.validate_python(raw_email)
            frozen_normalized = migration_0003._validate_canonical_email_frozen(raw_email)
            assert normalized == expected_canonical
            assert frozen_normalized == expected_canonical
            with sync_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users (id, email, password_hash, display_name) "
                        "VALUES (:id, :email, 'hash', 'Corpus User')"
                    ),
                    {"id": uuid.uuid4(), "email": normalized},
                )
            with sync_engine.begin() as conn:
                conn.execute(text("DELETE FROM users"))
        else:
            with pytest.raises(ValidationError):
                EMAIL_ADAPTER.validate_python(raw_email)
            with pytest.raises(ValueError):
                migration_0003._validate_canonical_email_frozen(raw_email)

        # 2. Check PostgreSQL ck_users_email_normalized directly on normalized candidate
        candidate = raw_email.strip().lower()
        with sync_engine.connect() as conn:
            try:
                conn.execute(
                    text(
                        "INSERT INTO users (id, email, password_hash, display_name) "
                        "VALUES (:id, :email, 'hash', 'Raw SQL User')"
                    ),
                    {"id": uuid.uuid4(), "email": candidate},
                )
                conn.commit()
                pg_accepted = True
            except IntegrityError:
                conn.rollback()
                pg_accepted = False
            assert pg_accepted is expect_accepted

        # 3. Raw un-normalized inputs with leading/trailing spaces or uppercase are also rejected
        #    by PostgreSQL's canonical CHECK even if normalizable at the application layer.
        if raw_email != candidate:
            with sync_engine.connect() as conn:
                with pytest.raises(IntegrityError):
                    conn.execute(
                        text(
                            "INSERT INTO users (id, email, password_hash, display_name) "
                            "VALUES (:id, :email, 'hash', 'Unnormalized SQL User')"
                        ),
                        {"id": uuid.uuid4(), "email": raw_email},
                    )
                conn.rollback()
    finally:
        sync_engine.dispose()
        from app.core.config import get_settings

        get_settings.cache_clear()
        os.environ.pop("DATABASE_URL", None)
