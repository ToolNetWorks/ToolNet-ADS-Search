from pathlib import Path

from backend.app.core.config import Settings
from backend.app.services.media._runtime import (
    LOCAL_INPUT_OPTIONS,
    demuxer_options,
    run_process,
    run_sync,
)
from backend.app.services.media.exceptions import (
    VideoInvalidStreamError,
    VideoOutputLimitError,
)
from backend.app.services.media.schemas import VideoMetadata


def candidate_timestamps(
    duration: float, maximum: int, fps: float
) -> tuple[float, ...]:
    # Never ask a sub-frame-duration clip for more timestamps than it can contain.
    count = min(maximum, max(1, int(duration * fps)))
    last = max(0.0, duration - 1 / fps)
    if count == 1:
        return (last / 2,)
    return tuple(last * index / (count - 1) for index in range(count))


async def extract_frame(
    path: Path,
    output: Path,
    timestamp: float,
    metadata: VideoMetadata,
    settings: Settings,
) -> bytes:
    dimension = min(
        settings.video_frame_max_dimension, settings.vision_max_image_dimension
    )
    maximum = min(settings.vision_max_image_bytes, 8_388_608)
    # FFmpeg autorotates using the display matrix before scaling. min(1,...) avoids
    # upscaling either axis; truncation introduces at most one pixel of rounding.
    scale = (
        f"scale=w='max(1,trunc(iw*min(1,min({dimension}/iw,{dimension}/ih))))':"
        f"h='max(1,trunc(ih*min(1,min({dimension}/iw,{dimension}/ih))))',setsar=1"
    )
    await run_process(
        [
            settings.ffmpeg_path,
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-xerror",
            *LOCAL_INPUT_OPTIONS,
            *demuxer_options(metadata.container),
            "-threads",
            str(settings.video_ffmpeg_threads),
            "-ss",
            f"{timestamp:.9f}",
            "-i",
            str(path),
            "-map",
            f"0:{metadata.stream_index}",
            "-an",
            "-sn",
            "-dn",
            "-vf",
            scale,
            "-filter_threads",
            "1",
            "-frames:v",
            "1",
            "-c:v",
            "mjpeg",
            "-threads",
            str(settings.video_ffmpeg_threads),
            "-q:v",
            "3",
            "-fs",
            str(maximum),
            "-f",
            "image2",
            "-update",
            "1",
            "-y",
            str(output),
        ],
        stdout_limit=1024,
    )

    def read_frame() -> bytes:
        try:
            size = output.stat().st_size
            if size >= maximum:
                raise VideoOutputLimitError()
            with output.open("rb") as source:
                payload = source.read(maximum + 1)
            if not payload:
                raise VideoInvalidStreamError()
            if len(payload) > maximum:
                raise VideoOutputLimitError()
            return payload
        except OSError:
            raise VideoInvalidStreamError() from None
        finally:
            output.unlink(missing_ok=True)

    return await run_sync(read_frame)
