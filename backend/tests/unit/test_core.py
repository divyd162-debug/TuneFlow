import io
import json
import logging

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.logging import (
    JsonLogFormatter,
    install_sensitive_data_filters,
    redact_sensitive_text,
)


def test_settings_parses_comma_separated_trusted_proxies() -> None:
    settings = Settings(trusted_proxy_ips="10.0.0.1, 127.0.0.1 , ::1")
    assert settings.trusted_proxy_ips == ["10.0.0.1", "127.0.0.1", "::1"]


def test_settings_normalizes_postgres_url_dialect() -> None:
    settings = Settings(database_url="postgresql://user:pass@localhost:5432/tuneflow")
    assert settings.database_url == "postgresql+psycopg://user:pass@localhost:5432/tuneflow"


def test_settings_playlist_limits_defaults_and_positive_values() -> None:
    defaults = Settings()
    assert defaults.max_playlists_per_user == 100
    assert defaults.max_playlist_tracks == 500

    custom = Settings(max_playlists_per_user=1, max_playlist_tracks=25)
    assert custom.max_playlists_per_user == 1
    assert custom.max_playlist_tracks == 25

    large = Settings(max_playlists_per_user=10_000_000, max_playlist_tracks=2_500_000_000)
    assert large.max_playlists_per_user == 10_000_000
    assert large.max_playlist_tracks == 2_500_000_000


@pytest.mark.parametrize(
    ("kwargs", "expected_msg"),
    [
        ({"max_playlists_per_user": 0}, "MAX_PLAYLISTS_PER_USER must be >= 1"),
        ({"max_playlists_per_user": -1}, "MAX_PLAYLISTS_PER_USER must be >= 1"),
        ({"max_playlist_tracks": 0}, "MAX_PLAYLIST_TRACKS must be >= 1"),
        ({"max_playlist_tracks": -50}, "MAX_PLAYLIST_TRACKS must be >= 1"),
    ],
)
def test_settings_playlist_limits_reject_zero_and_negative(
    kwargs: dict[str, int],
    expected_msg: str,
) -> None:
    with pytest.raises(ValidationError, match=expected_msg):
        Settings(**kwargs)


def test_settings_playback_events_defaults_and_positive_values() -> None:
    defaults = Settings()
    assert defaults.playback_events_rate_limit == 30
    assert defaults.playback_events_window_seconds == 60
    assert defaults.play_events_retention_days == 90

    custom = Settings(
        playback_events_rate_limit=1,
        playback_events_window_seconds=1,
        play_events_retention_days=1,
    )
    assert custom.playback_events_rate_limit == 1
    assert custom.playback_events_window_seconds == 1
    assert custom.play_events_retention_days == 1


@pytest.mark.parametrize(
    ("kwargs", "expected_msg"),
    [
        ({"playback_events_rate_limit": 0}, "PLAYBACK_EVENTS_RATE_LIMIT must be >= 1"),
        ({"playback_events_rate_limit": -5}, "PLAYBACK_EVENTS_RATE_LIMIT must be >= 1"),
        ({"playback_events_window_seconds": 0}, "PLAYBACK_EVENTS_WINDOW_SECONDS must be >= 1"),
        ({"playback_events_window_seconds": -10}, "PLAYBACK_EVENTS_WINDOW_SECONDS must be >= 1"),
        ({"play_events_retention_days": 0}, "PLAY_EVENTS_RETENTION_DAYS must be >= 1"),
        ({"play_events_retention_days": -30}, "PLAY_EVENTS_RETENTION_DAYS must be >= 1"),
    ],
)
def test_settings_playback_events_reject_zero_and_negative(
    kwargs: dict[str, int],
    expected_msg: str,
) -> None:
    with pytest.raises(ValidationError, match=expected_msg):
        Settings(**kwargs)


def test_redact_sensitive_text_masks_secrets_and_signatures() -> None:
    raw = "url=https://r2.example.com/song.mp3?X-Amz-Signature=deadbeef123&sig=feedface&cookie=abc"
    redacted = redact_sensitive_text(raw)
    assert "deadbeef123" not in redacted
    assert "feedface" not in redacted
    assert "cookie=[REDACTED]" in redacted
    assert "sig=[REDACTED]" in redacted
    assert "X-Amz-Signature=[REDACTED]" in redacted

    header_and_json = (
        '{"password": "my-secret-pass", "token": "raw-tok", "secret": "s3cr3t", '
        '"csrf_token": "v1.s.tok", "user_id": "u-1"} '
        "Authorization: Bearer top-secret-jwt "
        "Cookie: tuneflow_session=sess123; tuneflow_csrf=csrf456 "
        "Set-Cookie: tuneflow_preauth_nonce=nonce789; HttpOnly "
        "X-CSRF-Token: v1.p.hdrtok"
    )
    scrubbed = redact_sensitive_text(header_and_json)
    for leak in [
        "my-secret-pass",
        "raw-tok",
        "s3cr3t",
        "v1.s.tok",
        "top-secret-jwt",
        "sess123",
        "csrf456",
        "nonce789",
        "v1.p.hdrtok",
    ]:
        assert leak not in scrubbed
    assert '"user_id": "u-1"' in scrubbed
    assert '"password": "[REDACTED]"' in scrubbed
    assert '"token": "[REDACTED]"' in scrubbed
    assert '"secret": "[REDACTED]"' in scrubbed
    assert "Authorization: [REDACTED] " in scrubbed
    assert "Authorization: [REDACTED]]" not in scrubbed
    assert "Cookie: [REDACTED] Set-Cookie: [REDACTED] X-CSRF-Token: [REDACTED]" in scrubbed
    assert redact_sensitive_text(scrubbed) == scrubbed


def test_redact_cookie_headers_preserves_subsequent_diagnostic_fields() -> None:
    cookie_line = "Cookie: tuneflow_session=secret; other=value user_id=abc-123 request_id=req-42"
    assert (
        redact_sensitive_text(cookie_line) == "Cookie: [REDACTED] user_id=abc-123 request_id=req-42"
    )

    set_cookie_line = (
        "Set-Cookie: tuneflow_session=secret; Expires=Wed, 21 Oct 2026 07:28:00 GMT; "
        "Path=/; HttpOnly; SameSite=Lax user_id=abc-123"
    )
    scrubbed_set_cookie = redact_sensitive_text(set_cookie_line)
    assert "secret" not in scrubbed_set_cookie
    assert scrubbed_set_cookie == "Set-Cookie: [REDACTED] user_id=abc-123"

    quoted_cookie_line = 'Cookie: "tuneflow_session=secret; other=value" user_id=abc-123'
    assert redact_sensitive_text(quoted_cookie_line) == "Cookie: [REDACTED] user_id=abc-123"

    equals_and_colon_line = (
        "tuneflow_session=rawsess tuneflow_csrf: rawcsrf tuneflow_preauth_nonce=rawnonce "
        "token: rawtok secret=rawsec user_id=abc-123"
    )
    scrubbed_kv = redact_sensitive_text(equals_and_colon_line)
    for leak in ["rawsess", "rawcsrf", "rawnonce", "rawtok", "rawsec"]:
        assert leak not in scrubbed_kv
    assert "user_id=abc-123" in scrubbed_kv


def test_sensitive_filter_covers_root_and_non_propagating_uvicorn_handlers() -> None:
    logger_names = ["", "uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi"]
    captures: dict[str, tuple[logging.Logger, logging.Handler, io.StringIO, bool, bool]] = {}

    try:
        for name in logger_names:
            target = logging.getLogger(name)
            prev_propagate = target.propagate
            prev_disabled = target.disabled
            stream = io.StringIO()
            handler = logging.StreamHandler(stream)
            handler.setFormatter(JsonLogFormatter())
            target.addHandler(handler)
            target.disabled = False
            if name:
                target.propagate = False
            captures[name or "root"] = (target, handler, stream, prev_propagate, prev_disabled)

        install_sensitive_data_filters()

        for label, (target, _handler, stream, _pp, _pd) in captures.items():
            secret_pw = f"pw-{label}-secret"
            secret_sess = f"sess-{label}-secret"
            secret_csrf = f"csrf-{label}-secret"
            target.warning(
                "Auth check failed password=%s Cookie: tuneflow_session=%s; theme=dark "
                'X-CSRF-Token: %s {"password": "%s"} user_id=abc-123',
                secret_pw,
                secret_sess,
                secret_csrf,
                secret_pw,
            )
            emitted = stream.getvalue().strip().splitlines()[-1]
            parsed = json.loads(emitted)
            assert secret_pw not in emitted
            assert secret_sess not in emitted
            assert secret_csrf not in emitted
            assert "user_id=abc-123" in parsed["message"]
            assert "[REDACTED]]" not in parsed["message"]

            target.warning(
                "Mapping failed user_id=%(user_id)s secret=%(secret)s",
                {"user_id": "dict-user-9", "secret": f"map-{label}-secret"},
            )
            emitted_dict = stream.getvalue().strip().splitlines()[-1]
            parsed_dict = json.loads(emitted_dict)
            assert f"map-{label}-secret" not in emitted_dict
            assert parsed_dict["message"] == "Mapping failed user_id=dict-user-9 secret=[REDACTED]"
    finally:
        for _label, (target, handler, _stream, prev_propagate, prev_disabled) in captures.items():
            target.removeHandler(handler)
            target.propagate = prev_propagate
            target.disabled = prev_disabled


def test_sensitive_filter_preserves_exception_diagnostics_without_leaking_secrets() -> None:
    target = logging.getLogger("uvicorn.error")
    prev_propagate = target.propagate
    prev_disabled = target.disabled
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    target.addHandler(handler)
    target.disabled = False
    target.propagate = False

    try:
        install_sensitive_data_filters()
        try:
            raise ValueError(
                "Upstream auth rejected Cookie: tuneflow_session=exc-sess-secret; other=val "
                "password=exc-pw-secret user_id=diag-777"
            )
        except ValueError:
            target.exception("Auth pipeline failed for request_id=req-99")

        output = stream.getvalue()
        assert "exc-sess-secret" not in output
        assert "exc-pw-secret" not in output
        assert "Auth pipeline failed for request_id=req-99" in output
        assert "ValueError:" in output
        assert "Cookie: [REDACTED] password=[REDACTED] user_id=diag-777" in output
    finally:
        target.removeHandler(handler)
        target.propagate = prev_propagate
        target.disabled = prev_disabled


def test_sensitive_filter_preserves_uvicorn_access_formatter_args_tuple() -> None:
    from uvicorn.logging import AccessFormatter

    target = logging.getLogger("uvicorn.access")
    prev_propagate = target.propagate
    prev_disabled = target.disabled
    prev_level = target.level
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(AccessFormatter("%(client_addr)s - %(request_line)s %(status_code)s"))
    target.addHandler(handler)
    target.setLevel(logging.INFO)
    target.disabled = False
    target.propagate = False

    try:
        install_sensitive_data_filters()
        target.info(
            '%s - "%s %s HTTP/%s" %d',
            "::1:50001",
            "GET",
            "/api/v1/media/stream?key=demo/track.mp3&sig=supersecretsig",
            "1.1",
            200,
        )
        emitted = stream.getvalue()
        assert "supersecretsig" not in emitted
        assert "sig=[REDACTED]" in emitted
        assert "200" in emitted
    finally:
        target.removeHandler(handler)
        target.propagate = prev_propagate
        target.disabled = prev_disabled
        target.setLevel(prev_level)
