"""Isolated unit tests for the Playwright E2E database fixture safety guard."""

import importlib.util
import io
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest


def _load_db_fixture() -> Any:
    """Load sibling db_fixture module directly without requiring package restructuring."""
    module_name = "e2e_db_fixture_under_test"
    if module_name in sys.modules:
        return sys.modules[module_name]
    fixture_path = Path(__file__).with_name("db_fixture.py")
    spec = importlib.util.spec_from_file_location(module_name, fixture_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


db_fixture = _load_db_fixture()


@pytest.mark.parametrize(
    ("env_var", "raw_url", "expected_url"),
    [
        (
            "E2E_DATABASE_URL",
            "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test",
            "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test",
        ),
        (
            "E2E_DATABASE_URL",
            "postgresql://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test",
            "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test",
        ),
        (
            "DATABASE_URL",
            "postgresql+psycopg://ci_user:ci_pass@postgres:5432/tuneflow_test",
            "postgresql+psycopg://ci_user:ci_pass@postgres:5432/tuneflow_test",
        ),
        (
            "DATABASE_URL",
            "postgresql://ci_user:ci_pass@localhost:5433/another_test",
            "postgresql+psycopg://ci_user:ci_pass@localhost:5433/another_test",
        ),
        (
            "E2E_DATABASE_URL",
            "postgresql://u%40ser:p%40ss%2Fword%231@localhost:5433/tuneflow_test"
            "?sslmode=require&application_name=not_test_app",
            "postgresql+psycopg://u%40ser:p%40ss%2Fword%231@localhost:5433/tuneflow_test"
            "?sslmode=require&application_name=not_test_app",
        ),
        (
            "E2E_DATABASE_URL",
            "postgresql+psycopg://user:pass@localhost:5433/tuneflow%5Ftest",
            "postgresql+psycopg://user:pass@localhost:5433/tuneflow%5Ftest",
        ),
        (
            "E2E_DATABASE_URL",
            "postgresql+psycopg://[::1]:5433/tuneflow_test",
            "postgresql+psycopg://[::1]:5433/tuneflow_test",
        ),
        (
            "E2E_DATABASE_URL",
            "postgresql+psycopg:///tuneflow_test?host=/var/run/postgresql",
            "postgresql+psycopg:///tuneflow_test?host=/var/run/postgresql",
        ),
    ],
)
def test_accepts_valid_test_database_urls(
    monkeypatch: pytest.MonkeyPatch,
    env_var: str,
    raw_url: str,
    expected_url: str,
) -> None:
    monkeypatch.delenv("E2E_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv(env_var, raw_url)

    assert db_fixture._get_sync_db_url() == expected_url


def test_defaults_to_tuneflow_test_when_env_vars_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("E2E_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert (
        db_fixture._get_sync_db_url()
        == "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test"
    )


@pytest.mark.parametrize(
    "invalid_url",
    [
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow",
        "postgresql://tuneflow:tuneflow_dev@localhost:5433/tuneflow_dev",
        "postgresql+psycopg://tuneflow:tuneflow_prod@db.example.com:5432/tuneflow_production",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/postgres",
        "postgresql+psycopg://user_test:pass_test@localhost:5433/tuneflow",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/",
        "postgresql+psycopg://tuneflow:tuneflow_dev@db_test:5433",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/_test",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test/extra",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow#_test",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test#frag",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test?dbname=tuneflow",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test?service=prod",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:badport/tuneflow_test",
        "postgresql+psycopg://tuneflow:tuneflow_dev@:5433/tuneflow_test",
        "postgresql:/tuneflow:tuneflow_dev@localhost:5433/tuneflow_test",
        "not-a-database-url",
        "   ",
        "sqlite:///tmp/tuneflow_test.db",
        "sqlite:///tmp/fake_test",
        "mysql+pymysql://tuneflow:pass@localhost:3306/tuneflow_test",
        "postgresql+asyncpg://tuneflow:pass@localhost:5433/tuneflow_test",
        "postgres://tuneflow:pass@localhost:5433/tuneflow_test",
        "http://localhost:5433/tuneflow_test",
    ],
)
def test_rejects_non_test_malformed_and_unsupported_urls(
    monkeypatch: pytest.MonkeyPatch,
    invalid_url: str,
) -> None:
    monkeypatch.setenv("E2E_DATABASE_URL", invalid_url)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError, match="_test"):
        db_fixture._get_sync_db_url()


def test_precedence_e2e_database_url_overrides_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "E2E_DATABASE_URL",
        "postgresql://user:pass@localhost:5433/another_test",
    )
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:pass@localhost:5433/tuneflow_test",
    )
    assert (
        db_fixture._get_sync_db_url()
        == "postgresql+psycopg://user:pass@localhost:5433/another_test"
    )

    # Valid E2E_DATABASE_URL also succeeds when DATABASE_URL points at non-test DB.
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://user:pass@localhost:5433/tuneflow",
    )
    assert (
        db_fixture._get_sync_db_url()
        == "postgresql+psycopg://user:pass@localhost:5433/another_test"
    )


@pytest.mark.parametrize(
    "bad_e2e_url",
    [
        "postgresql+psycopg://user:pass@localhost:5433/tuneflow",
        "postgresql+psycopg://user:pass@localhost:5433/tuneflow_dev",
        "sqlite:///tmp/tuneflow_test",
        "not-a-url",
    ],
)
def test_fail_closed_invalid_e2e_url_does_not_fallback_to_valid_database_url(
    monkeypatch: pytest.MonkeyPatch,
    bad_e2e_url: str,
) -> None:
    monkeypatch.setenv("E2E_DATABASE_URL", bad_e2e_url)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test",
    )

    with pytest.raises(RuntimeError, match="_test"):
        db_fixture._get_sync_db_url()


def test_fail_closed_invalid_database_url_does_not_fallback_to_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("E2E_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_production",
    )

    with pytest.raises(RuntimeError, match="_test"):
        db_fixture._get_sync_db_url()


def test_fail_closed_rejects_invalid_default_db_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("E2E_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(
        db_fixture,
        "DEFAULT_DB_URL",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow",
    )

    with pytest.raises(RuntimeError, match="_test"):
        db_fixture._get_sync_db_url()


@pytest.mark.parametrize(
    "leaky_url",
    [
        "postgresql+psycopg://audit_secret_user_987:audit_secret_pass_654@prod.internal:5432/tuneflow_production?token=secret_tok_321",
        "postgresql://audit_secret_user_987:audit_secret_pass_654@prod.internal:5432",
        "postgresql+psycopg://audit_secret_user_987:audit_secret_pass_654@prod.internal:badport/tuneflow_test",
        "postgresql+psycopg://audit_secret_user_987:audit_secret_pass_654@prod.internal:5432/tuneflow_test?dbname=tuneflow",
        "mysql://audit_secret_user_987:audit_secret_pass_654@prod.internal:3306/tuneflow_test",
        "audit_secret_user_987:audit_secret_pass_654@prod.internal/tuneflow",
    ],
)
def test_error_messages_never_leak_url_or_credentials(
    monkeypatch: pytest.MonkeyPatch,
    leaky_url: str,
) -> None:
    monkeypatch.setenv("E2E_DATABASE_URL", leaky_url)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError) as exc_info:
        db_fixture._get_sync_db_url()

    message = str(exc_info.value)
    assert leaky_url not in message
    assert "audit_secret_user_987" not in message
    assert "audit_secret_pass_654" not in message
    assert "secret_tok_321" not in message
    assert "prod.internal" not in message


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(
            {
                "action": "seed-user",
                "email": "listener@example.com",
                "password": "Correct Horse Battery 2026!",
                "display_name": "Listener",
            },
            id="seed-user",
        ),
        pytest.param(
            {"action": "revoke-sessions", "email": "listener@example.com"},
            id="revoke-sessions",
        ),
        pytest.param(
            {"action": "get-user-record", "email": "listener@example.com"},
            id="get-user-record",
        ),
        pytest.param(
            {
                "action": "verify-rbac-dependency",
                "listener_email": "listener@example.com",
                "admin_email": "admin@example.com",
            },
            id="verify-rbac-dependency",
        ),
    ],
)
def test_all_fixture_operations_reject_invalid_url_before_db_access_or_hashing(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
) -> None:
    monkeypatch.setenv(
        "E2E_DATABASE_URL",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_dev",
    )
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test",
    )

    mock_create_engine = MagicMock(side_effect=AssertionError("create_engine must not be called"))
    mock_hash_password = MagicMock(side_effect=AssertionError("_hash_password must not be called"))
    monkeypatch.setattr(db_fixture, "create_engine", mock_create_engine)
    monkeypatch.setattr(db_fixture, "_hash_password", mock_hash_password)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))

    with pytest.raises(RuntimeError, match="_test"):
        db_fixture.main()

    mock_create_engine.assert_not_called()
    mock_hash_password.assert_not_called()


def test_valid_test_url_reaches_create_engine_with_normalized_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "E2E_DATABASE_URL",
        "postgresql://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test",
    )

    mock_conn = MagicMock()
    mock_conn.execute.return_value.rowcount = 2
    mock_engine = MagicMock()
    mock_engine.begin.return_value.__enter__.return_value = mock_conn
    mock_create_engine = MagicMock(return_value=mock_engine)
    monkeypatch.setattr(db_fixture, "create_engine", mock_create_engine)

    result = db_fixture._revoke_sessions({"email": "user@example.com"})

    assert result == {"revoked_count": 2}
    mock_create_engine.assert_called_once_with(
        "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test"
    )
    mock_engine.dispose.assert_called_once()
