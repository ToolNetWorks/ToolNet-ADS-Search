"""Synthetic local media only; no binary fixture is kept in the repository."""

import shutil
import subprocess
from pathlib import Path

import pytest


def require_ffmpeg() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Real video integration requires both FFmpeg and FFprobe")


def make_video(
    path: Path,
    *,
    size: str = "320x180",
    duration: float = 2,
    fps: int = 8,
    pattern: str = "testsrc2",
    audio: bool = False,
) -> Path:
    require_ffmpeg()
    source = (
        f"color=c=black:s={size}:r={fps}"
        if pattern == "black"
        else f"{pattern}=size={size}:rate={fps}"
    )
    arguments = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        source,
    ]
    if audio:
        arguments.extend(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000"])
    encoder = "libvpx-vp9" if path.suffix == ".webm" else "libx264"
    arguments.extend(
        [
            "-t",
            str(duration),
            "-c:v",
            encoder,
            "-threads",
            "1",
            "-filter_threads",
            "1",
            "-pix_fmt",
            "yuv420p",
        ]
    )
    if encoder == "libx264":
        arguments.extend(["-preset", "ultrafast", "-crf", "18"])
    if pattern == "static":
        raise ValueError("Use make_static_video for static frames")
    arguments.extend(["-c:a", "aac"] if audio else ["-an"])
    arguments.append(str(path))
    subprocess.run(arguments, check=True, capture_output=True, timeout=30)
    return path


def make_static_video(path: Path) -> Path:
    require_ffmpeg()
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=1",
            "-vf",
            "loop=loop=-1:size=1:start=0",
            "-t",
            "2",
            "-r",
            "8",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "0",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            "-an",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path
