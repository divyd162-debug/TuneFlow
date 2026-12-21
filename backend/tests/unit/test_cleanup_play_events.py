import argparse
import io
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from app.core.config import get_settings
from scripts.cleanup_play_events import (
    DEFAULT_BATCH_SIZE,
    CleanupResult,
    build_parser,
    cleanup_play_events,
    compute_retention_cutoff,
    count_expired_play_events,
    main,
    run_cleanup_cli,
)


class _DummySession:
    def __init__(self) -> None:
        self.closed = False
        self.rolled_back = False

    async def rollback(self) -> None:
        self.rolled_back = True


def _make_dummy_factory(session: _DummySession) -> Any:
    @asynccontextmanager
    async def _factory() -> Any:
        try:
            yield session
        finally:
            session.closed = True

    return _factory


def test_build_parser_defaults_and_positive_overrides() -> None:
    parser = build_parser()
    defaults = parser.parse_args([])
    assert defaults.retention_days is None
    assert defaults.batch_size == DEFAULT_BATCH_SIZE == 1000
    assert defaults.dry_run is False

    custom = parser.parse_args(["--retention-days", "30", "--batch-size", "250", "--dry-run"])
    assert custom.retention_days == 30
    assert custom.batch_size == 250
    assert custom.dry_run is True


@pytest.mark.parametrize(
    "argv",
    [
        ["--retention-days", "0"],
        ["--retention-days", "-1"],
        ["--retention-days", "abc"],
        ["--batch-size", "0"],
        ["--batch-size", "-50"],
        ["--batch-size", "1.5"],
    ],
)
def test_build_parser_rejects_invalid_arguments(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(argv)
    assert exc_info.value.code == 2
    stderr = capsys.readouterr().err
    assert "Expected a positive integer" in stderr


def test_compute_retention_cutoff_utc_normalization_and_validation() -> None:
    fixed_plus_530 = datetime(
        2026, 12, 22, 5, 30, 0, tzinfo=timezone(timedelta(hours=5, minutes=30))
    )
    cutoff = compute_retention_cutoff(retention_days=90, now=fixed_plus_530)
    assert cutoff.tzinfo == UTC
    assert cutoff == datetime(2026, 12, 22, 0, 0, 0, tzinfo=UTC) - timedelta(days=90)

    with pytest.raises(ValueError, match="retention_days"):
        compute_retention_cutoff(retention_days=0, now=fixed_plus_530)
    with pytest.raises(ValueError, match="retention_days"):
        compute_retention_cutoff(retention_days=-5, now=fixed_plus_530)
    with pytest.raises(ValueError, match="retention_days"):
        compute_retention_cutoff(retention_days=True, now=fixed_plus_530)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timezone-aware"):
        compute_retention_cutoff(retention_days=90, now=datetime(2026, 12, 22, 0, 0, 0))


async def test_helpers_reject_naive_cutoff_and_invalid_batch_size() -> None:
    dummy: Any = _DummySession()
    naive = datetime(2026, 9, 1, 0, 0, 0)
    aware = datetime(2026, 9, 1, 0, 0, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="timezone-aware"):
        await count_expired_play_events(dummy, cutoff=naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        await cleanup_play_events(dummy, cutoff=naive, batch_size=10)
    with pytest.raises(ValueError, match="batch_size"):
        await cleanup_play_events(dummy, cutoff=aware, batch_size=0)
    with pytest.raises(ValueError, match="batch_size"):
        await cleanup_play_events(dummy, cutoff=aware, batch_size=-2)
    with pytest.raises(ValueError, match="batch_size"):
        await cleanup_play_events(dummy, cutoff=aware, batch_size=True)  # type: ignore[arg-type]


async def test_run_cleanup_cli_uses_settings_default_and_dry_run_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PLAY_EVENTS_RETENTION_DAYS", "45")
    get_settings.cache_clear()
    try:
        assert get_settings().play_events_retention_days == 45
        session = _DummySession()
        disposed = 0

        async def _dispose() -> None:
            nonlocal disposed
            disposed += 1

        async def _fake_count(_session: Any, *, cutoff: datetime) -> int:
            assert cutoff == datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)
            return 17

        monkeypatch.setattr("scripts.cleanup_play_events.count_expired_play_events", _fake_count)
        out, err = io.StringIO(), io.StringIO()
        args = build_parser().parse_args(["--dry-run", "--batch-size", "250"])

        code = await run_cleanup_cli(
            args,
            session_factory=_make_dummy_factory(session),
            dispose_engine=_dispose,
            now=datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC),
            out=out,
            err=err,
        )
    finally:
        get_settings.cache_clear()

    assert code == 0
    assert session.closed is True
    assert disposed == 1
    assert err.getvalue() == ""
    stdout = out.getvalue()
    assert "(dry-run)" in stdout
    assert "retention_days=45" in stdout
    assert "cutoff=2026-11-07T12:00:00+00:00" in stdout
    assert "batch_size=250" in stdout
    assert "Eligible rows for deletion: 17" in stdout
    assert "no rows were deleted" in stdout
    assert "point-in-time" in stdout


async def test_run_cleanup_cli_actual_output_and_error_redacts_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed_now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)

    # Success path reports batch progress and final summary.
    ok_session = _DummySession()
    ok_disposed = 0

    async def _ok_dispose() -> None:
        nonlocal ok_disposed
        ok_disposed += 1

    async def _fake_cleanup_ok(
        _session: Any,
        *,
        cutoff: datetime,
        batch_size: int,
        on_batch: Any,
    ) -> CleanupResult:
        assert cutoff == fixed_now - timedelta(days=90)
        assert batch_size == 2
        on_batch(1, 2, 2)
        on_batch(2, 1, 3)
        return CleanupResult(batches_committed=2, total_deleted=3)

    monkeypatch.setattr("scripts.cleanup_play_events.cleanup_play_events", _fake_cleanup_ok)
    out, err = io.StringIO(), io.StringIO()
    code = await run_cleanup_cli(
        build_parser().parse_args(["--batch-size", "2"]),
        session_factory=_make_dummy_factory(ok_session),
        dispose_engine=_ok_dispose,
        now=fixed_now,
        retention_days_default=90,
        out=out,
        err=err,
    )
    assert code == 0
    assert ok_session.closed is True
    assert ok_disposed == 1
    assert err.getvalue() == ""
    stdout = out.getvalue()
    assert "Batch 1: deleted 2 rows (cumulative=2)" in stdout
    assert "Batch 2: deleted 1 rows (cumulative=3)" in stdout
    assert "3 rows deleted across 2 batch(es)." in stdout

    # Error path must never leak credentials or exception message text.
    fail_session = _DummySession()
    fail_disposed = 0

    async def _fail_dispose() -> None:
        nonlocal fail_disposed
        fail_disposed += 1

    async def _fake_cleanup_fail(
        _session: Any,
        *,
        cutoff: datetime,
        batch_size: int,
        on_batch: Any,
    ) -> CleanupResult:
        on_batch(1, 2, 2)
        raise RuntimeError("postgresql+psycopg://admin:super_secret_pw@db.internal/tuneflow")

    monkeypatch.setattr("scripts.cleanup_play_events.cleanup_play_events", _fake_cleanup_fail)
    out_fail, err_fail = io.StringIO(), io.StringIO()
    code_fail = await run_cleanup_cli(
        build_parser().parse_args(["--batch-size", "2"]),
        session_factory=_make_dummy_factory(fail_session),
        dispose_engine=_fail_dispose,
        now=fixed_now,
        retention_days_default=90,
        out=out_fail,
        err=err_fail,
    )
    assert code_fail == 1
    assert fail_session.closed is True
    assert fail_disposed == 1
    combined = out_fail.getvalue() + err_fail.getvalue()
    assert "super_secret_pw" not in combined
    assert "postgresql+psycopg://" not in combined
    assert "after 1 committed batch(es) (2 rows deleted): RuntimeError" in err_fail.getvalue()


async def test_run_cleanup_cli_dry_run_error_and_programmatic_bad_namespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _DummySession()
    disposed = 0

    async def _dispose() -> None:
        nonlocal disposed
        disposed += 1

    async def _boom(_session: Any, *, cutoff: datetime) -> int:
        raise RuntimeError("secret-token-value")

    monkeypatch.setattr("scripts.cleanup_play_events.count_expired_play_events", _boom)
    out, err = io.StringIO(), io.StringIO()
    code = await run_cleanup_cli(
        build_parser().parse_args(["--dry-run"]),
        session_factory=_make_dummy_factory(session),
        dispose_engine=_dispose,
        now=datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC),
        retention_days_default=90,
        out=out,
        err=err,
    )
    assert code == 1
    assert session.closed is True
    assert disposed == 1
    assert "secret-token-value" not in (out.getvalue() + err.getvalue())
    assert "Play event cleanup dry-run failed: RuntimeError" in err.getvalue()

    bad_ns = argparse.Namespace(retention_days=90, batch_size=0, dry_run=False)
    err_bad = io.StringIO()
    code_bad = await run_cleanup_cli(
        bad_ns,
        session_factory=_make_dummy_factory(session),
        dispose_engine=_dispose,
        now=datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC),
        out=io.StringIO(),
        err=err_bad,
    )
    assert code_bad == 1
    assert disposed == 2
    assert "batch_size must be a positive integer" in err_bad.getvalue()


def test_prod_help_succeeds_without_secrets_or_db_init() -> None:
    backend_dir = Path(__file__).resolve().parents[2]
    isolated_env = {
        "PATH": os.environ.get("PATH", ""),
        "APP_ENV": "production",
    }
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.cleanup_play_events", "--help"],
        cwd=backend_dir,
        env=isolated_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0
    assert "usage: cleanup_play_events.py" in proc.stdout
    assert "--retention-days" in proc.stdout
    assert "--batch-size" in proc.stdout
    assert "--dry-run" in proc.stdout
    combined = proc.stdout + proc.stderr
    assert "Traceback" not in combined
    assert "ValidationError" not in combined
    assert "SECRET" not in combined
    assert "ephemeral" not in combined
    assert proc.stderr == ""

    import_probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, scripts.cleanup_play_events; "
                "assert 'app.core.database' not in sys.modules; "
                "assert 'app.models.playback' not in sys.modules"
            ),
        ],
        cwd=backend_dir,
        env=isolated_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert import_probe.returncode == 0, import_probe.stderr


@pytest.mark.parametrize(
    "cli_args",
    [
        ["--dry-run"],
        ["--retention-days", "30"],
    ],
)
def test_prod_execution_with_incomplete_settings_fails_safely_without_disclosure(
    cli_args: list[str],
) -> None:
    backend_dir = Path(__file__).resolve().parents[2]
    secret_pw = "super_secret_prod_pw"
    fake_dsn = f"postgresql+psycopg://admin:{secret_pw}@invalid.example:5432/tuneflow"
    isolated_env = {
        "PATH": os.environ.get("PATH", ""),
        "APP_ENV": "production",
        "DATABASE_URL": fake_dsn,
    }
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.cleanup_play_events", *cli_args],
        cwd=backend_dir,
        env=isolated_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 1
    combined = proc.stdout + proc.stderr
    assert "Traceback" not in combined
    assert "input_value" not in combined
    assert secret_pw not in combined
    assert "postgresql+psycopg://" not in combined
    assert "invalid.example" not in combined
    assert proc.stdout == ""
    assert proc.stderr.strip() == "Play event cleanup configuration failed: ValidationError"


async def test_run_cleanup_cli_handles_programmatic_validation_error_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("MEDIA_SIGNING_SECRET", "short-secret-value")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:pw_secret@db.internal/tf")
    get_settings.cache_clear()
    session = _DummySession()
    disposed = 0

    async def _dispose() -> None:
        nonlocal disposed
        disposed += 1

    try:
        out, err = io.StringIO(), io.StringIO()
        code = await run_cleanup_cli(
            build_parser().parse_args(["--dry-run"]),
            session_factory=_make_dummy_factory(session),
            dispose_engine=_dispose,
            now=datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC),
            out=out,
            err=err,
        )
    finally:
        get_settings.cache_clear()

    assert code == 1
    assert session.closed is False
    assert disposed == 1
    combined = out.getvalue() + err.getvalue()
    assert "short-secret-value" not in combined
    assert "pw_secret" not in combined
    assert "db.internal" not in combined
    assert "input_value" not in combined
    assert out.getvalue() == ""
    assert err.getvalue().strip() == "Play event cleanup configuration failed: ValidationError"


async def test_run_cleanup_cli_redacts_disposer_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _DummySession()

    async def _fake_count(_session: Any, *, cutoff: datetime) -> int:
        return 0

    async def _boom_dispose() -> None:
        raise RuntimeError("postgresql+psycopg://admin:dispose_secret@db.internal/tf")

    monkeypatch.setattr("scripts.cleanup_play_events.count_expired_play_events", _fake_count)
    out, err = io.StringIO(), io.StringIO()
    code = await run_cleanup_cli(
        build_parser().parse_args(["--dry-run"]),
        session_factory=_make_dummy_factory(session),
        dispose_engine=_boom_dispose,
        now=datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC),
        retention_days_default=90,
        out=out,
        err=err,
    )
    assert code == 1
    assert session.closed is True
    combined = out.getvalue() + err.getvalue()
    assert "dispose_secret" not in combined
    assert "db.internal" not in combined
    assert "Play event cleanup resource disposal failed: RuntimeError" in err.getvalue()
