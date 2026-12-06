import json
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalog import Track
from scripts.generate_demo_audio import (
    DEMO_TRACK_SPECS,
    generate_demo_audio,
    require_ffmpeg_binaries,
    verify_mp3_file,
)
from scripts.seed import _id, seed_catalog


def test_missing_ffmpeg_and_ffprobe_give_helpful_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("scripts.generate_demo_audio.shutil.which", lambda _name: None)
    with pytest.raises(RuntimeError) as exc_info:
        require_ffmpeg_binaries()
    assert "brew install ffmpeg" in str(exc_info.value)
    assert "sudo apt-get install ffmpeg" in str(exc_info.value)

    monkeypatch.setattr(
        "scripts.generate_demo_audio.shutil.which",
        lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None,
    )
    with pytest.raises(RuntimeError) as exc_info2:
        require_ffmpeg_binaries()
    assert "ffprobe" in str(exc_info2.value)
    assert "brew install ffmpeg" in str(exc_info2.value)


def test_verify_mp3_file_rejects_empty_and_corrupt_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_file = tmp_path / "empty.mp3"
    empty_file.write_bytes(b"")
    with pytest.raises(RuntimeError, match="empty"):
        verify_mp3_file(empty_file, "/usr/bin/ffprobe")

    corrupt_file = tmp_path / "corrupt.mp3"
    corrupt_file.write_bytes(b"not-an-mp3")

    def fake_ffprobe_fail(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["ffprobe"], returncode=1, stdout="", stderr="Invalid data"
        )

    monkeypatch.setattr("scripts.generate_demo_audio.subprocess.run", fake_ffprobe_fail)
    with pytest.raises(RuntimeError, match="ffprobe failed"):
        verify_mp3_file(corrupt_file, "/usr/bin/ffprobe")

    def fake_ffprobe_wrong_codec(
        *_args: object, **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["ffprobe"],
            returncode=0,
            stdout=json.dumps({"streams": [{"codec_name": "aac"}], "format": {"duration": "5.0"}}),
            stderr="",
        )

    monkeypatch.setattr("scripts.generate_demo_audio.subprocess.run", fake_ffprobe_wrong_codec)
    with pytest.raises(RuntimeError, match="not a valid MP3"):
        verify_mp3_file(corrupt_file, "/usr/bin/ffprobe")


def test_generate_demo_audio_creates_and_verifies_all_tracks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "scripts.generate_demo_audio.shutil.which",
        lambda name: f"/usr/bin/{name}",
    )

    def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[0].endswith("ffmpeg"):
            out_path = Path(cmd[-1])
            out_path.write_bytes(b"ID3" + b"\xff\xfb\x90\x00" * 64)
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout=json.dumps(
                {"streams": [{"codec_name": "mp3"}], "format": {"duration": "7.500"}}
            ),
            stderr="",
        )

    monkeypatch.setattr("scripts.generate_demo_audio.subprocess.run", fake_run)

    results = generate_demo_audio(media_root=tmp_path)
    assert len(results) == len(DEMO_TRACK_SPECS)
    for item in results:
        assert item.content_type == "audio/mpeg"
        assert item.duration_ms == 7500
        assert item.size_bytes == 3 + 4 * 64
        assert (tmp_path / item.audio_key).exists()


async def test_seed_rejects_missing_or_empty_media_without_partial_db_writes(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    # No files in tmp_path -> must fail before inserting any rows
    with pytest.raises(RuntimeError, match="missing"):
        await seed_catalog(
            db_session,
            media_root=tmp_path,
            verify_media=True,
            metadata_inspector=lambda p: (5000, p.stat().st_size),
        )

    tracks = (await db_session.execute(select(Track))).scalars().all()
    assert tracks == []

    # Create 8 files, leave 9th empty -> must fail with zero partial writes
    (tmp_path / "demo").mkdir(parents=True)
    for spec in DEMO_TRACK_SPECS[:-1]:
        (tmp_path / spec.audio_key).write_bytes(b"ID3" + b"\x00" * 100)
    (tmp_path / DEMO_TRACK_SPECS[-1].audio_key).write_bytes(b"")

    with pytest.raises(RuntimeError, match="empty"):
        await seed_catalog(
            db_session,
            media_root=tmp_path,
            verify_media=True,
            metadata_inspector=lambda p: (5000, p.stat().st_size),
        )

    tracks_after = (await db_session.execute(select(Track))).scalars().all()
    assert tracks_after == []


async def test_seed_updates_only_audio_metadata_preserving_protected_fields(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    (tmp_path / "demo").mkdir(parents=True)
    for idx, spec in enumerate(DEMO_TRACK_SPECS, start=1):
        (tmp_path / spec.audio_key).write_bytes(b"ID3" + (b"\x01" * (100 * idx)))

    await seed_catalog(
        db_session,
        media_root=tmp_path,
        verify_media=True,
        metadata_inspector=lambda p: (4321, p.stat().st_size),
    )

    # Manually edit protected catalog fields on track 1
    track1_id = _id("track:1")
    await db_session.execute(
        update(Track)
        .where(Track.id == track1_id)
        .values(
            title="Curated Title Override",
            track_number=9,
            disc_number=2,
            is_explicit=True,
            license_name="CC BY 4.0",
            license_url="https://creativecommons.org/licenses/by/4.0/",
            attribution="Manual Attribution",
        )
    )
    await db_session.commit()

    # Change on-disk MP3 size/duration and re-run seed_catalog
    first_path = tmp_path / DEMO_TRACK_SPECS[0].audio_key
    first_path.write_bytes(b"ID3" + b"\x02" * 999)

    await seed_catalog(
        db_session,
        media_root=tmp_path,
        verify_media=True,
        metadata_inspector=lambda p: (8765, p.stat().st_size),
    )
    db_session.expire_all()

    refreshed = (await db_session.execute(select(Track).where(Track.id == track1_id))).scalar_one()
    # Audio metadata WAS updated
    assert refreshed.audio_key == DEMO_TRACK_SPECS[0].audio_key
    assert refreshed.content_type == "audio/mpeg"
    assert refreshed.size_bytes == 1002
    assert refreshed.duration_ms == 8765

    # Protected catalog metadata WAS NOT overwritten
    assert refreshed.title == "Curated Title Override"
    assert refreshed.track_number == 9
    assert refreshed.disc_number == 2
    assert refreshed.is_explicit is True
    assert refreshed.license_name == "CC BY 4.0"
    assert refreshed.license_url == "https://creativecommons.org/licenses/by/4.0/"
    assert refreshed.attribution == "Manual Attribution"
