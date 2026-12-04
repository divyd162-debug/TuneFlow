from app.core.config import Settings
from app.core.logging import redact_sensitive_text


def test_settings_parses_comma_separated_trusted_proxies() -> None:
    settings = Settings(trusted_proxy_ips="10.0.0.1, 127.0.0.1 , ::1")
    assert settings.trusted_proxy_ips == ["10.0.0.1", "127.0.0.1", "::1"]


def test_settings_normalizes_postgres_url_dialect() -> None:
    settings = Settings(database_url="postgresql://user:pass@localhost:5432/tuneflow")
    assert settings.database_url == "postgresql+psycopg://user:pass@localhost:5432/tuneflow"


def test_redact_sensitive_text_masks_secrets_and_signatures() -> None:
    raw = "url=https://r2.example.com/song.mp3?X-Amz-Signature=deadbeef123&cookie=abc"
    redacted = redact_sensitive_text(raw)
    assert "deadbeef123" not in redacted
    assert "cookie=[REDACTED]" in redacted
    assert "X-Amz-Signature=[REDACTED]" in redacted
