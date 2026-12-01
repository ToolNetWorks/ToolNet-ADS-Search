import json
import math
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import ValidationError

from backend.app.core.config import Settings
from backend.app.services.media._runtime import (
    LOCAL_INPUT_OPTIONS,
    demuxer_options,
    run_process,
)
from backend.app.services.media.exceptions import (
    VideoInvalidStreamError,
    VideoTooLongError,
    VideoUnsupportedFormatError,
)
from backend.app.services.media.schemas import VideoMetadata


def _ebml_integer(
    header: bytes, offset: int, *, identifier: bool = False
) -> tuple[int, int]:
    if offset >= len(header) or not header[offset]:
        raise VideoUnsupportedFormatError()
    length = 9 - header[offset].bit_length()
    if length > 8 or offset + length > len(header):
        raise VideoUnsupportedFormatError()
    value = int.from_bytes(header[offset : offset + length], "big")
    if not identifier:
        value &= (1 << (7 * length)) - 1
    return value, offset + length


def sniff_container(header: bytes) -> Literal["mov", "webm"]:
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        # EBML DocType must be webm, not an arbitrary Matroska container.
        size, offset = _ebml_integer(header, 4)
        end = offset + size
        if end > len(header):
            raise VideoUnsupportedFormatError()
        while offset < end:
            element, offset = _ebml_integer(header, offset, identifier=True)
            size, offset = _ebml_integer(header, offset)
            if offset + size > end:
                raise VideoUnsupportedFormatError()
            if element == 0x4282:
                if header[offset : offset + size] == b"webm":
                    return "webm"
                raise VideoUnsupportedFormatError()
            offset += size
        raise VideoUnsupportedFormatError()
    if len(header) < 12:
        raise VideoUnsupportedFormatError()
    atom = header[4:8]
    if atom in {b"moov", b"mdat", b"wide", b"free", b"skip"}:
        return "mov"
    if atom != b"ftyp":
        raise VideoUnsupportedFormatError()
    brand = header[8:12]
    if brand not in {
        b"isom",
        b"iso2",
        b"iso3",
        b"iso4",
        b"iso5",
        b"iso6",
        b"iso7",
        b"iso8",
        b"iso9",
        b"av01",
        b"avc1",
        b"mp41",
        b"mp42",
        b"qt  ",
        b"M4V ",
        b"dash",
        b"MSNV",
        b"cmfc",
        b"cmfs",
    }:
        raise VideoUnsupportedFormatError()
    return "mov"


def parse_metadata(
    payload: bytes, container: Literal["mov", "webm"], settings: Settings
) -> VideoMetadata:
    try:
        document: dict[str, Any] = json.loads(payload)
        if not isinstance(document, dict):
            raise TypeError
        media_format = document["format"]
        if not isinstance(media_format, dict):
            raise TypeError
        expected = "mov" if container == "mov" else "webm"
        if expected not in media_format["format_name"].split(","):
            raise VideoUnsupportedFormatError()
        streams = document["streams"]
        if not isinstance(streams, list) or any(
            not isinstance(item, dict) for item in streams
        ):
            raise TypeError
        stream = next(
            item
            for item in streams
            if item.get("codec_type") == "video"
            and not item.get("disposition", {}).get("attached_pic", 0)
        )
        width, height = int(stream["width"]), int(stream["height"])
        if width * height > min(settings.vision_max_image_pixels, 40_000_000):
            raise ValueError
        # Include both durations: a forged short stream must not bypass the limit.
        durations = [
            float(item["duration"])
            for item in (media_format, stream)
            if item.get("duration") not in (None, "N/A")
        ]
        if not durations or any(
            not math.isfinite(value) or value <= 0 for value in durations
        ):
            raise ValueError
        duration = max(durations)
        if duration > settings.video_max_duration:
            raise VideoTooLongError()
        fps = float(Fraction(stream.get("avg_frame_rate", "0/0")))
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError
        rotation_value = stream.get("tags", {}).get("rotate", 0)
        for side_data in stream.get("side_data_list", []):
            if "rotation" in side_data:
                rotation_value = side_data["rotation"]
        raw_rotation = float(rotation_value)
        if not math.isfinite(raw_rotation) or raw_rotation % 90:
            raise ValueError
        rotation = cast(Literal[0, 90, 180, 270], int(raw_rotation) % 360)
        # Non-square pixels need explicit display-aspect resampling; reject for now.
        if stream.get("sample_aspect_ratio", "1:1") not in {"1:1", "N/A", "0:1"}:
            raise ValueError
        if rotation in {90, 270}:
            width, height = height, width
        orientation: Literal["landscape", "portrait", "square"] = (
            "landscape"
            if width > height
            else "portrait"
            if height > width
            else "square"
        )
        return VideoMetadata(
            duration_seconds=duration,
            width=width,
            height=height,
            fps=fps,
            codec=stream["codec_name"],
            rotation_degrees=rotation,
            orientation=orientation,
            stream_index=stream["index"],
            container=container,
        )
    except (
        KeyError,
        TypeError,
        ValueError,
        StopIteration,
        ZeroDivisionError,
        OverflowError,
        ValidationError,
    ):
        raise VideoInvalidStreamError() from None


async def probe_video(
    path: Path, container: Literal["mov", "webm"], settings: Settings
) -> VideoMetadata:
    payload = await run_process(
        [
            settings.ffprobe_path,
            "-v",
            "error",
            *LOCAL_INPUT_OPTIONS,
            *demuxer_options(container),
            "-threads",
            str(settings.video_ffmpeg_threads),
            "-show_entries",
            (
                "format=format_name,duration:stream=index,codec_type,codec_name,width,height,"
                "avg_frame_rate,duration,sample_aspect_ratio:stream_disposition=attached_pic:"
                "stream_tags=rotate:stream_side_data=rotation"
            ),
            "-of",
            "json",
            str(path),
        ]
    )
    return parse_metadata(payload, container, settings)
