import asyncio
import os
import stat
import time
import weakref
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from backend.app.core.config import Settings, get_settings
from backend.app.services.media._runtime import run_sync
from backend.app.services.media.exceptions import (
    VideoInvalidStreamError,
    VideoTimeoutError,
    VideoTooLargeError,
    VideoValidationError,
)
from backend.app.services.media.extractor import candidate_timestamps, extract_frame
from backend.app.services.media.probe import probe_video, sniff_container
from backend.app.services.media.schemas import VideoFrame, VideoProcessingResult
from backend.app.services.media.selector import assess_frame, select_frames
from backend.app.services.vision.exceptions import VisionError
from backend.app.services.vision.preprocessor import ImagePreprocessor

# One shared gate per event loop, including across service instances. Reject a
# conflicting limit rather than silently making a second, independent semaphore.
_gates: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]
] = weakref.WeakKeyDictionary()


def _job_gate(limit: int) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    current = _gates.get(loop)
    if current is not None:
        if current[0] != limit:
            raise ValueError(
                "Video services on the same loop must share a concurrency limit"
            )
        return current[1]
    gate = asyncio.Semaphore(limit)
    _gates[loop] = (limit, gate)
    return gate


def _stage_video(
    source: Path, target: Path, maximum: int, deadline: float
) -> tuple[str, Literal["mov", "webm"]]:
    descriptor: int | None = None
    try:
        # No symlinks, devices or FIFOs; nonblocking open prevents a FIFO hang.
        descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
            raise VideoValidationError()
        if info.st_size > maximum:
            raise VideoTooLargeError()
        digest = sha256()
        total = 0
        header = b""
        with os.fdopen(descriptor, "rb") as reader:
            descriptor = None
            with target.open("xb") as writer:
                while chunk := reader.read(1024 * 1024):
                    if time.monotonic() >= deadline:
                        raise VideoTimeoutError()
                    total += len(chunk)
                    if total > maximum:
                        raise VideoTooLargeError()
                    if not header:
                        header = chunk[:4096]
                    digest.update(chunk)
                    writer.write(chunk)
        if total != info.st_size:
            raise VideoValidationError()
        return digest.hexdigest(), sniff_container(header)
    except OSError:
        raise VideoValidationError() from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


class VideoProcessingService:
    """Local file → bounded candidate frames → selected Vision-compatible images.

    No network fetch, AI client, persistence, cache or upload endpoint is involved.
    Caller retains ownership of the source; all working files are private and temporary.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.preprocessor = ImagePreprocessor(self.settings)

    async def process(self, source: Path | str) -> VideoProcessingResult:
        if (
            not isinstance(source, (str, Path))
            or not str(source).strip()
            or "\x00" in str(source)
        ):
            raise VideoValidationError()
        if isinstance(source, str) and "://" in source:
            raise VideoValidationError()
        started = time.monotonic()
        deadline = started + self.settings.video_process_timeout
        try:
            # Queue wait is part of the same deadline as copying, probing and extraction.
            async with asyncio.timeout_at(
                asyncio.get_running_loop().time() + self.settings.video_process_timeout
            ):
                async with _job_gate(self.settings.video_max_concurrent_jobs):
                    return await self._process(Path(source), started, deadline)
        except TimeoutError:
            raise VideoTimeoutError() from None

    async def _process(
        self, source: Path, started: float, deadline: float
    ) -> VideoProcessingResult:
        with TemporaryDirectory(prefix="toolnet-video-") as directory:
            staged = Path(directory) / "input.media"
            video_hash, container = await run_sync(
                lambda: _stage_video(
                    source,
                    staged,
                    self.settings.video_max_bytes,
                    deadline,
                )
            )
            metadata = await probe_video(staged, container, self.settings)
            candidates: list[VideoFrame] = []
            for timestamp in candidate_timestamps(
                metadata.duration_seconds,
                self.settings.video_candidate_frames,
                metadata.fps,
            ):
                payload = await extract_frame(
                    staged,
                    Path(directory) / "frame.jpg",
                    timestamp,
                    metadata,
                    self.settings,
                )
                try:
                    frame = await run_sync(
                        partial(self._prepare_frame, payload, timestamp)
                    )
                except VisionError:
                    raise VideoInvalidStreamError() from None
                candidates.append(frame)
            selected = select_frames(candidates, self.settings.video_selected_frames)
            return VideoProcessingResult(
                video_sha256=video_hash,
                duration_seconds=metadata.duration_seconds,
                width=metadata.width,
                height=metadata.height,
                fps=metadata.fps,
                codec=metadata.codec,
                orientation=metadata.orientation,
                rotation_degrees=metadata.rotation_degrees,
                candidate_frame_count=len(candidates),
                selected_frames=selected,
                processing_time_ms=(time.monotonic() - started) * 1000,
            )

    def _prepare_frame(self, payload: bytes, timestamp: float) -> VideoFrame:
        return assess_frame(self.preprocessor.prepare(payload), timestamp)
