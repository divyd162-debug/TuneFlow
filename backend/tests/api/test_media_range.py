import logging
import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.logging import SensitiveDataFilter, redact_sensitive_text
from app.modules.media.local import LocalStorage, sign_media_url

TEST_SECRET = "0123456789abcdef" * 4


@pytest.fixture()
def media_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    media_root = tmp_path / "media"
    (media_root / "demo").mkdir(parents=True)
    (media_root / "demo" / "sample.mp3").write_bytes(b"0123456789" * 10)  # 100 bytes
    (media_root / "demo" / "empty.mp3").write_bytes(b"")

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LOCAL_MEDIA_ROOT", str(media_root))
    monkeypatch.setenv("MEDIA_SIGNING_SECRET", TEST_SECRET)
    get_settings.cache_clear()
    try:
        yield media_root
    finally:
        get_settings.cache_clear()


def _signed_path(key: str = "demo/sample.mp3", ttl: int = 300) -> str:
    storage = LocalStorage(local_media_root="./data/media", signing_secret=TEST_SECRET)
    url, _ = storage.create_read_url(key, ttl)
    return url


async def test_get_and_head_with_valid_signature(
    client: httpx.AsyncClient, media_env: Path
) -> None:
    url = _signed_path()

    get_resp = await client.get(url)
    assert get_resp.status_code == 200
    assert get_resp.headers["content-type"] == "audio/mpeg"
    assert get_resp.headers["content-length"] == "100"
    assert get_resp.headers["accept-ranges"] == "bytes"
    assert get_resp.headers["cache-control"] == "private, no-store"
    assert get_resp.content == b"0123456789" * 10

    head_resp = await client.head(url)
    assert head_resp.status_code == 200
    assert head_resp.headers["content-type"] == "audio/mpeg"
    assert head_resp.headers["content-length"] == "100"
    assert head_resp.headers["accept-ranges"] == "bytes"
    assert head_resp.headers["cache-control"] == "private, no-store"
    assert head_resp.content == b""


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
async def test_non_read_methods_rejected(
    client: httpx.AsyncClient, media_env: Path, method: str
) -> None:
    url = _signed_path()
    resp = await client.request(method, url)
    assert resp.status_code in (403, 405)


async def test_signature_tamper_expiry_and_method_mismatch_rejected(
    client: httpx.AsyncClient, media_env: Path
) -> None:
    url = _signed_path()
    parsed = urlparse(url)
    qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}

    # Tampered signature
    bad_sig = qs | {"sig": "0" * 64}
    resp = await client.get(parsed.path, params=bad_sig)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "media_url_expired"

    # Tampered key
    bad_key = qs | {"key": "demo/other.mp3"}
    assert (await client.get(parsed.path, params=bad_key)).status_code == 403

    # URL-encoded traversal key
    traversal_url = f"{parsed.path}?key=%2e%2e/secret.mp3&exp={qs['exp']}&m=GET&sig={qs['sig']}"
    assert (await client.get(traversal_url)).status_code == 403

    # Expired URL
    expired_exp = int(time.time()) - 10
    expired_sig = sign_media_url(TEST_SECRET, "GET", "demo/sample.mp3", expired_exp)
    resp = await client.get(
        parsed.path,
        params={"key": "demo/sample.mp3", "exp": expired_exp, "m": "GET", "sig": expired_sig},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "media_url_expired"

    # Method-mismatched capability (m=HEAD or m=PUT)
    future_exp = int(time.time()) + 300
    for bad_method in ("HEAD", "PUT"):
        m_sig = sign_media_url(TEST_SECRET, bad_method, "demo/sample.mp3", future_exp)
        resp = await client.get(
            parsed.path,
            params={"key": "demo/sample.mp3", "exp": future_exp, "m": bad_method, "sig": m_sig},
        )
        assert resp.status_code == 403

    # Missing params / non-int exp
    assert (await client.get(parsed.path, params={"key": "demo/sample.mp3"})).status_code == 403
    assert (
        await client.get(
            parsed.path,
            params={"key": "demo/sample.mp3", "exp": "not-an-int", "m": "GET", "sig": "abc"},
        )
    ).status_code == 403


async def test_range_206_bounded_open_ended_and_suffix(
    client: httpx.AsyncClient, media_env: Path
) -> None:
    url = _signed_path()

    # Bounded range
    r1 = await client.get(url, headers={"Range": "bytes=0-9"})
    assert r1.status_code == 206
    assert r1.headers["content-range"] == "bytes 0-9/100"
    assert r1.headers["content-length"] == "10"
    assert r1.content == b"0123456789"

    # Bounded range clamped at EOF
    r2 = await client.get(url, headers={"Range": "bytes=90-9999"})
    assert r2.status_code == 206
    assert r2.headers["content-range"] == "bytes 90-99/100"
    assert r2.headers["content-length"] == "10"
    assert r2.content == b"0123456789"

    # Open-ended range
    r3 = await client.get(url, headers={"Range": "bytes=85-"})
    assert r3.status_code == 206
    assert r3.headers["content-range"] == "bytes 85-99/100"
    assert r3.headers["content-length"] == "15"
    assert r3.content == b"567890123456789"

    # Suffix range
    r4 = await client.get(url, headers={"Range": "bytes=-5"})
    assert r4.status_code == 206
    assert r4.headers["content-range"] == "bytes 95-99/100"
    assert r4.headers["content-length"] == "5"
    assert r4.content == b"56789"

    # Suffix range larger than file
    r5 = await client.get(url, headers={"Range": "bytes=-500"})
    assert r5.status_code == 206
    assert r5.headers["content-range"] == "bytes 0-99/100"
    assert r5.headers["content-length"] == "100"


@pytest.mark.parametrize(
    "bad_range",
    [
        "bytes=100-110",
        "bytes=100-",
        "bytes=20-10",
        "bytes=-0",
        "bytes=99999999999999999999-",
    ],
)
async def test_range_416_unsatisfiable(
    client: httpx.AsyncClient, media_env: Path, bad_range: str
) -> None:
    url = _signed_path()
    resp = await client.get(url, headers={"Range": bad_range})
    assert resp.status_code == 416
    assert resp.headers["content-range"] == "bytes */100"
    assert resp.headers["accept-ranges"] == "bytes"


async def test_empty_file_range_and_full_get(client: httpx.AsyncClient, media_env: Path) -> None:
    url = _signed_path("demo/empty.mp3")

    full_resp = await client.get(url)
    assert full_resp.status_code == 200
    assert full_resp.headers["content-length"] == "0"
    assert full_resp.content == b""

    range_resp = await client.get(url, headers={"Range": "bytes=0-0"})
    assert range_resp.status_code == 416
    assert range_resp.headers["content-range"] == "bytes */0"


@pytest.mark.parametrize(
    "ignored_range",
    [
        "bytes=abc-def",
        "bytes=-",
        "items=0-5",
        "bytes=0-10, 20-30",
    ],
)
async def test_malformed_unsupported_and_multirange_serve_200(
    client: httpx.AsyncClient, media_env: Path, ignored_range: str
) -> None:
    url = _signed_path()
    resp = await client.get(url, headers={"Range": ignored_range})
    assert resp.status_code == 200
    assert resp.headers["content-length"] == "100"
    assert len(resp.content) == 100


async def test_large_file_streams_in_64kb_chunks_without_full_buffering(
    client: httpx.AsyncClient, media_env: Path
) -> None:
    large_size = 16 * 1024 * 1024  # 16 MB
    large_file = media_env / "demo" / "large.mp3"
    large_file.write_bytes(b"A" * large_size)

    # 1. Verify LocalStorage.open_range_stream yields 64 KB chunks without full-file buffering
    storage = LocalStorage(local_media_root=media_env, signing_secret=TEST_SECRET)
    storage_chunk_sizes = [
        len(chunk) async for chunk in storage.open_range_stream("demo/large.mp3", 0, large_size - 1)
    ]
    assert sum(storage_chunk_sizes) == large_size
    assert len(storage_chunk_sizes) == 256
    assert max(storage_chunk_sizes) == 65536

    # 2. Verify HTTP endpoint streams the full 16 MB payload cleanly
    url = _signed_path("demo/large.mp3")
    total_received = 0
    async with client.stream("GET", url) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-length"] == str(large_size)
        async for chunk in resp.aiter_bytes(chunk_size=65536):
            assert len(chunk) <= 65536
            total_received += len(chunk)

    assert total_received == large_size


def test_sig_redacted_in_app_and_access_logs() -> None:
    sample_url = "/api/v1/media/stream?key=demo/a.mp3&exp=12345&m=GET&sig=deadbeef123456"
    redacted = redact_sensitive_text(sample_url)
    assert "deadbeef123456" not in redacted
    assert "sig=[REDACTED]" in redacted

    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:5000", "GET", sample_url, "1.1", 200),
        exc_info=None,
    )
    assert SensitiveDataFilter().filter(record) is True
    formatted = record.getMessage()
    assert "deadbeef123456" not in formatted
    assert "sig=[REDACTED]" in formatted


def test_production_requires_strong_media_signing_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MEDIA_SIGNING_SECRET", raising=False)
    prod_base: dict[str, object] = {
        "app_env": "production",
        "frontend_origin": "https://app.tuneflow.app",
        "csrf_secret": "y" * 32,
        "rate_limit_key_secret": "z" * 32,
    }

    # Missing or blank secret in production
    with pytest.raises(ValidationError):
        Settings(app_env="production")

    with pytest.raises(ValidationError):
        Settings(**prod_base, media_signing_secret="")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        Settings(**prod_base, media_signing_secret="   ")  # type: ignore[arg-type]

    # Insufficient-length secret (< 32 bytes)
    with pytest.raises(ValidationError):
        Settings(**prod_base, media_signing_secret="too-short")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        Settings(**prod_base, media_signing_secret="a" * 31)  # type: ignore[arg-type]

    # Valid >= 32-byte secrets
    valid = Settings(**prod_base, media_signing_secret="x" * 32)  # type: ignore[arg-type]
    assert len(valid.media_signing_secret.encode("utf-8")) == 32

    generated = secrets.token_urlsafe(32)
    valid_generated = Settings(**prod_base, media_signing_secret=generated)  # type: ignore[arg-type]
    assert len(valid_generated.media_signing_secret.encode("utf-8")) >= 32
