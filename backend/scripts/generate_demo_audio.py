"""Development-only synthetic MP3 generator using local FFmpeg/FFprobe binaries.

This script is strictly a local development and fixture-generation tool.
FastAPI has zero runtime dependency on FFmpeg or FFprobe.
"""

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings

INSTALL_HINT = (
    "Install FFmpeg locally:\n"
    "  macOS:         brew install ffmpeg\n"
    "  Ubuntu/Debian: sudo apt-get install ffmpeg\n"
    "Verify installation:\n"
    "  ffmpeg -version && ffprobe -version"
)


@dataclass(frozen=True, slots=True)
class DemoTrackSpec:
    """Synthesis parameters for a license-free synthetic demo track."""

    audio_key: str
    frequency_hz: int
    duration_seconds: int


@dataclass(frozen=True, slots=True)
class VerifiedAudioMetadata:
    """Verified audio metadata extracted from a real MP3 file on disk."""

    audio_key: str
    content_type: str
    size_bytes: int
    duration_ms: int


DEMO_TRACK_SPECS: tuple[DemoTrackSpec, ...] = (
    DemoTrackSpec("demo/glass-skyline.mp3", frequency_hz=220, duration_seconds=8),
    DemoTrackSpec("demo/signal-drift.mp3", frequency_hz=262, duration_seconds=7),
    DemoTrackSpec("demo/harbor-lights.mp3", frequency_hz=294, duration_seconds=9),
    DemoTrackSpec("demo/afterglow.mp3", frequency_hz=330, duration_seconds=6),
    DemoTrackSpec("demo/tape-static.mp3", frequency_hz=349, duration_seconds=7),
    DemoTrackSpec("demo/rain-on-concrete.mp3", frequency_hz=392, duration_seconds=8),
    DemoTrackSpec("demo/static-bloom.mp3", frequency_hz=440, duration_seconds=7),
    DemoTrackSpec("demo/quiet-orbit.mp3", frequency_hz=494, duration_seconds=8),
    DemoTrackSpec("demo/quiet-orbit-archived.mp3", frequency_hz=523, duration_seconds=6),
)


def require_ffmpeg_binaries() -> tuple[str, str]:
    """Ensure both `ffmpeg` and `ffprobe` are available on PATH."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError(f"'ffmpeg' binary not found on PATH.\n{INSTALL_HINT}")

    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        raise RuntimeError(f"'ffprobe' binary not found on PATH.\n{INSTALL_HINT}")

    return ffmpeg_bin, ffprobe_bin


def verify_mp3_file(file_path: Path, ffprobe_bin: str) -> tuple[int, int]:
    """Verify an MP3 file via ffprobe and return `(duration_ms, size_bytes)`."""
    if not file_path.exists() or not file_path.is_file():
        raise RuntimeError(f"Audio file missing: {file_path}")

    size_bytes = file_path.stat().st_size
    if size_bytes <= 0:
        raise RuntimeError(f"Audio file is empty: {file_path}")

    result = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "json",
            str(file_path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {file_path}: {result.stderr.strip()}")

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid ffprobe JSON output for {file_path}") from exc

    streams = payload.get("streams", [])
    if not any(stream.get("codec_name") == "mp3" for stream in streams):
        raise RuntimeError(f"File is not a valid MP3 stream: {file_path}")

    raw_duration = payload.get("format", {}).get("duration")
    try:
        duration_seconds = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"Missing or invalid duration in {file_path}") from exc

    duration_ms = round(duration_seconds * 1000)
    if duration_ms <= 0:
        raise RuntimeError(f"Non-positive duration ({duration_ms} ms) in {file_path}")

    return duration_ms, size_bytes


def generate_demo_audio(media_root: Path | None = None) -> list[VerifiedAudioMetadata]:
    """Synthesize and verify all demo MP3 files under `LOCAL_MEDIA_ROOT/demo/`."""
    ffmpeg_bin, ffprobe_bin = require_ffmpeg_binaries()
    root = (media_root or Path(get_settings().local_media_root)).resolve()
    demo_dir = root / "demo"
    demo_dir.mkdir(parents=True, exist_ok=True)

    verified: list[VerifiedAudioMetadata] = []
    for spec in DEMO_TRACK_SPECS:
        final_path = root / spec.audio_key
        final_path.parent.mkdir(parents=True, exist_ok=True)

        fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".mp3", dir=final_path.parent)
        os.close(fd)
        tmp_path = Path(tmp_name)

        try:
            cmd = [
                ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={spec.frequency_hz}:duration={spec.duration_seconds}",
                "-codec:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(tmp_path),
            ]
            proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"ffmpeg failed for {spec.audio_key}: {proc.stderr.strip()}")

            duration_ms, size_bytes = verify_mp3_file(tmp_path, ffprobe_bin)
            os.replace(tmp_path, final_path)
            verified.append(
                VerifiedAudioMetadata(
                    audio_key=spec.audio_key,
                    content_type="audio/mpeg",
                    size_bytes=size_bytes,
                    duration_ms=duration_ms,
                )
            )
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    return verified


def main() -> None:
    results = generate_demo_audio()
    for item in results:
        print(f"Generated {item.audio_key}: {item.duration_ms} ms, {item.size_bytes} bytes")


if __name__ == "__main__":
    main()
