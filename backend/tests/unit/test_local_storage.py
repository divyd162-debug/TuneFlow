import os
from pathlib import Path

import pytest

from app.core.errors import AppError
from app.modules.media.local import LocalStorage, validate_media_key

TEST_SECRET = "a" * 64


@pytest.fixture()
def media_root(tmp_path: Path) -> Path:
    root = tmp_path / "media"
    root.mkdir()
    (root / "demo").mkdir()
    (root / "demo" / "track.mp3").write_bytes(b"ID3" + b"\x00" * 1021)
    return root


@pytest.fixture()
def storage(media_root: Path) -> LocalStorage:
    return LocalStorage(local_media_root=media_root, signing_secret=TEST_SECRET)


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "   ",
        " demo/track.mp3",
        "demo/track.mp3 ",
        "/demo/track.mp3",
        "demo/track.mp3/",
        "demo//track.mp3",
        "demo\\track.mp3",
        "demo/track\x00.mp3",
        "../secret.mp3",
        "demo/../secret.mp3",
        "demo/./track.mp3",
        "%2e%2e/secret.mp3",
        "demo/track name.mp3",
        "demo/track$1.mp3",
    ],
)
def test_validate_media_key_rejects_malformed_and_traversal_keys(bad_key: str) -> None:
    with pytest.raises(AppError) as exc_info:
        validate_media_key(bad_key)
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "invalid_media_key"


async def test_rejects_symlink_escaping_root(
    tmp_path: Path, media_root: Path, storage: LocalStorage
) -> None:
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"secret-outside")
    escape_link = media_root / "demo" / "escape.mp3"
    escape_link.symlink_to(outside)

    with pytest.raises(AppError) as exc_info:
        await storage.head_object("demo/escape.mp3")
    assert exc_info.value.status_code == 403
    assert str(media_root) not in exc_info.value.message


async def test_rejects_symlink_pointing_inside_root(
    media_root: Path, storage: LocalStorage
) -> None:
    internal_link = media_root / "demo" / "alias.mp3"
    internal_link.symlink_to(media_root / "demo" / "track.mp3")

    with pytest.raises(AppError) as exc_info:
        await storage.head_object("demo/alias.mp3")
    assert exc_info.value.status_code == 403
    assert str(media_root) not in exc_info.value.message


async def test_rejects_symlink_in_intermediate_directory(
    tmp_path: Path, media_root: Path, storage: LocalStorage
) -> None:
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "song.mp3").write_bytes(b"outside")
    (media_root / "linked_dir").symlink_to(outside_dir)

    try:
        info = await storage.head_object("linked_dir/song.mp3")
        assert info is None
    except AppError as exc:
        assert exc.status_code in (403, 404)
        assert str(media_root) not in exc.message

    with pytest.raises(AppError) as exc_info:
        async for _ in storage.open_range_stream("linked_dir/song.mp3", 0, 10):
            pass
    assert exc_info.value.status_code in (403, 404)
    assert str(media_root) not in exc_info.value.message


async def test_missing_file_returns_none_and_stream_raises_404(
    media_root: Path, storage: LocalStorage
) -> None:
    assert await storage.head_object("demo/does-not-exist.mp3") is None

    with pytest.raises(AppError) as exc_info:
        async for _ in storage.open_range_stream("demo/does-not-exist.mp3", 0, 10):
            pass
    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "media_not_found"
    assert str(media_root) not in exc_info.value.message


async def test_directory_and_fifo_rejected_as_not_found(
    media_root: Path, storage: LocalStorage
) -> None:
    assert await storage.head_object("demo") is None

    fifo_path = media_root / "demo" / "pipe.mp3"
    os.mkfifo(fifo_path)
    assert await storage.head_object("demo/pipe.mp3") is None


async def test_head_object_and_open_range_stream_valid_file(storage: LocalStorage) -> None:
    info = await storage.head_object("demo/track.mp3")
    assert info is not None
    assert info.size_bytes == 1024
    assert info.content_type == "audio/mpeg"

    chunks = [
        chunk async for chunk in storage.open_range_stream("demo/track.mp3", 0, 9, chunk_size=4)
    ]
    assert chunks == [b"ID3\x00", b"\x00\x00\x00\x00", b"\x00\x00"]
