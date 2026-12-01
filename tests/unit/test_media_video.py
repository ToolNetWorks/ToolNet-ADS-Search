import asyncio
import os
import subprocess
from hashlib import sha256
from io import BytesIO

import pytest
from PIL import Image

from backend.app.core.config import Settings
from backend.app.services.media import VideoProcessingService, video
from backend.app.services.media.exceptions import (
    VideoDependencyError,
    VideoInvalidStreamError,
    VideoTimeoutError,
    VideoTooLargeError,
    VideoTooLongError,
    VideoUnsupportedFormatError,
    VideoValidationError,
)
from backend.app.services.vision.preprocessor import ImagePreprocessor
from backend.app.services.vision.schemas import ImageRecognitionRequest, PreparedImage
from tests.fixtures.video import make_static_video, make_video


def service(**overrides):
    return VideoProcessingService(Settings(_env_file=None, **overrides))


@pytest.fixture
def private_temp(tmp_path, monkeypatch):
    directory = tmp_path / "working"
    directory.mkdir()
    original = video.TemporaryDirectory

    def temporary_directory(**kwargs):
        return original(dir=directory, **kwargs)

    monkeypatch.setattr(video, "TemporaryDirectory", temporary_directory)
    return directory


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "suffix,size,audio,orientation",
    [
        (".mp4", "320x180", True, "landscape"),
        (".mov", "180x320", False, "portrait"),
        (".webm", "320x180", False, "landscape"),
    ],
)
async def test_real_containers_metadata_frames_and_vision_contract(
    tmp_path,
    private_temp,
    suffix,
    size,
    audio,
    orientation,
):
    source = make_video(tmp_path / f"fixture{suffix}", size=size, audio=audio)
    original_bytes = source.read_bytes()
    result = await service().process(source)
    width, height = map(int, size.split("x"))
    assert result.video_sha256 == sha256(original_bytes).hexdigest()
    assert source.read_bytes() == original_bytes
    assert 1.9 <= result.duration_seconds <= 2.1
    assert (result.width, result.height) == (width, height)
    assert result.fps == 8
    assert result.codec in {"h264", "vp9"}
    assert result.orientation == orientation
    assert result.candidate_frame_count == 12
    assert 1 <= result.selected_frame_count <= 4
    assert result.processing_time_ms > 0
    assert list(private_temp.iterdir()) == []
    for frame in result.selected_frames:
        assert isinstance(frame.image, PreparedImage)
        assert frame.width <= width and frame.height <= height
        assert frame.sha256 == sha256(frame.image.data).hexdigest()
        assert 0 <= frame.timestamp_seconds < result.duration_seconds
        # TASK 04.2 can pass the payload through Vision without an AI call here.
        request = ImageRecognitionRequest(image=frame.image.data)
        assert (
            ImagePreprocessor(Settings(_env_file=None)).prepare(request).width == width
        )
        with Image.open(BytesIO(frame.image.data)) as decoded:
            assert decoded.size == (frame.width, frame.height)
    serialized = result.model_dump_json()
    assert '"selected_frame_count":' in serialized
    assert '"image":' not in serialized and '"data":' not in serialized
    assert str(source) not in repr(result)


@pytest.mark.asyncio
async def test_actual_format_wins_over_filename(tmp_path):
    source = make_video(tmp_path / "real.mp4")
    disguised = source.rename(tmp_path / "upload.txt")
    result = await service().process(disguised)
    assert result.codec == "h264"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "size,expected",
    [
        ("1600x900", (1280, 720)),
        ("900x1600", (720, 1280)),
    ],
)
async def test_large_frames_resize_without_cropping(tmp_path, size, expected):
    source = make_video(tmp_path / "large.mp4", size=size, duration=0.5)
    result = await service(video_candidate_frames=2, video_selected_frames=2).process(
        source
    )
    assert result.selected_frame_count > 0
    assert all(
        (frame.width, frame.height) == expected for frame in result.selected_frames
    )


@pytest.mark.asyncio
async def test_rotation_metadata_is_applied_before_scaling(tmp_path):
    source = make_video(tmp_path / "normal.mp4")
    rotated = tmp_path / "rotated.mp4"
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-display_rotation",
            "90",
            "-i",
            str(source),
            "-c",
            "copy",
            str(rotated),
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    result = await service(video_candidate_frames=2, video_selected_frames=2).process(
        rotated
    )
    assert (result.width, result.height) == (180, 320)
    assert result.orientation == "portrait"
    assert result.rotation_degrees in {90, 270}
    assert result.selected_frames
    assert all(
        (frame.width, frame.height) == (180, 320) for frame in result.selected_frames
    )


@pytest.mark.asyncio
async def test_identical_frames_are_deduplicated(tmp_path):
    result = await service().process(make_static_video(tmp_path / "static.mp4"))
    assert result.candidate_frame_count == 12
    assert result.selected_frame_count == 1


@pytest.mark.asyncio
async def test_all_black_video_returns_no_usable_frames(tmp_path, private_temp):
    source = make_video(tmp_path / "black.mp4", pattern="black")
    result = await service().process(source)
    assert result.candidate_frame_count == 12
    assert result.selected_frames == ()
    assert result.selected_frame_count == 0
    assert list(private_temp.iterdir()) == []


@pytest.mark.asyncio
async def test_corrupt_video_is_rejected_and_temporary_files_removed(
    tmp_path, private_temp
):
    source = tmp_path / "corrupt.mp4"
    source.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 50)
    with pytest.raises(VideoInvalidStreamError):
        await service().process(source)
    assert list(private_temp.iterdir()) == []


@pytest.mark.asyncio
async def test_audio_only_container_is_rejected(tmp_path):
    # Generate the container locally; no audio stream is required on valid video.
    make_video(tmp_path / "seed.mp4", duration=0.5)
    source = tmp_path / "audio.mp4"
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440",
            "-t",
            "0.5",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    with pytest.raises(VideoInvalidStreamError):
        await service().process(source)


@pytest.mark.asyncio
async def test_oversize_sparse_file_is_rejected_before_probe(
    tmp_path, private_temp, monkeypatch
):
    source = make_video(tmp_path / "oversize.mp4", duration=0.5)
    with source.open("r+b") as writer:
        writer.truncate(104857601)

    async def forbidden(*args, **kwargs):
        raise AssertionError("Oversized input must not reach FFprobe")

    monkeypatch.setattr(video, "probe_video", forbidden)
    with pytest.raises(VideoTooLargeError):
        await service().process(source)
    assert list(private_temp.iterdir()) == []


@pytest.mark.asyncio
async def test_real_overlong_video_is_rejected_before_extraction(
    tmp_path, private_temp
):
    source = make_video(tmp_path / "long.mp4", size="64x64", duration=181, fps=1)
    with pytest.raises(VideoTooLongError):
        await service().process(source)
    assert list(private_temp.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source",
    [
        "",
        "https://example.invalid/video.mp4",
        "file:///etc/passwd",
        "/nonexistent/video.mp4",
        "invalid\x00.mp4",
    ],
)
async def test_nonlocal_or_missing_inputs_are_rejected(source):
    with pytest.raises(VideoValidationError):
        await service().process(source)


@pytest.mark.asyncio
async def test_symlink_fifo_directory_and_fake_mp4_are_rejected(tmp_path):
    source = tmp_path / "fake.mp4"
    source.write_bytes(b"#EXTM3U\nhttps://example.invalid/source")
    link = tmp_path / "link.mp4"
    link.symlink_to(source)
    fifo = tmp_path / "fifo.mp4"
    os.mkfifo(fifo)
    for target in (link, fifo, tmp_path):
        with pytest.raises(VideoValidationError):
            await service().process(target)
    with pytest.raises(VideoUnsupportedFormatError):
        await service().process(source)


@pytest.mark.asyncio
async def test_missing_ffprobe_and_ffmpeg_are_reported(tmp_path, private_temp):
    source = make_video(tmp_path / "valid.mp4")
    for option in ("ffmpeg_path", "ffprobe_path"):
        with pytest.raises(VideoDependencyError):
            await service(**{option: "/nonexistent/video-tool"}).process(source)
        assert list(private_temp.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("phase", ["probe", "extract"])
async def test_deadline_or_cancellation_kills_subprocess_and_cleans_files(
    tmp_path,
    private_temp,
    monkeypatch,
    cancel,
    phase,
):
    source = make_video(tmp_path / "valid.mp4")
    real_spawn = asyncio.create_subprocess_exec
    running = asyncio.Event()
    processes = []

    async def hung_spawn(*arguments, **kwargs):
        if phase == "extract" and arguments[0] == "ffprobe":
            return await real_spawn(*arguments, **kwargs)
        # A real FFmpeg process reads the source in real time, indefinitely.
        process = await real_spawn(
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-re",
            "-stream_loop",
            "-1",
            "-threads",
            "1",
            "-i",
            str(source),
            "-f",
            "null",
            "-",
            **kwargs,
        )
        processes.append(process)
        running.set()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", hung_spawn)
    task = asyncio.create_task(service(video_process_timeout=0.3).process(source))
    await asyncio.wait_for(running.wait(), 2)
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else VideoTimeoutError):
        await task
    assert processes and all(process.returncode is not None for process in processes)
    for process in processes:
        with pytest.raises(ProcessLookupError):
            os.kill(process.pid, 0)
    assert list(private_temp.iterdir()) == []


@pytest.mark.asyncio
async def test_concurrency_is_shared_across_instances_and_queue_has_deadline(
    tmp_path,
    monkeypatch,
):
    source = make_video(tmp_path / "valid.mp4", duration=0.5)
    entered = asyncio.Event()
    release = asyncio.Event()
    original = video.probe_video
    calls = 0

    async def paused_probe(*args, **kwargs):
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(video, "probe_video", paused_probe)
    first = asyncio.create_task(service().process(source))
    await asyncio.wait_for(entered.wait(), 2)
    with pytest.raises(VideoTimeoutError):
        await service(video_process_timeout=0.05).process(source)
    assert calls == 1
    release.set()
    assert (await first).selected_frame_count > 0
    # Cancellation/timeout did not leak a semaphore permit.
    assert (await service().process(source)).selected_frame_count > 0


@pytest.mark.asyncio
async def test_job_does_not_block_event_loop(tmp_path, monkeypatch):
    import threading

    source = make_video(tmp_path / "valid.mp4", duration=0.5)
    started = threading.Event()
    release = threading.Event()
    original = video._stage_video

    def paused_stage(*arguments):
        started.set()
        assert release.wait(2)
        return original(*arguments)

    monkeypatch.setattr(video, "_stage_video", paused_stage)
    task = asyncio.create_task(service().process(source))
    async with asyncio.timeout(2):
        while not started.is_set():
            await asyncio.sleep(0.005)
    release.set()
    assert (await task).selected_frame_count > 0


@pytest.mark.asyncio
async def test_commands_are_local_bounded_and_use_exec(tmp_path, monkeypatch):
    source = make_video(tmp_path / "valid.mp4")
    original = asyncio.create_subprocess_exec
    commands = []

    async def recorded_spawn(*arguments, **kwargs):
        commands.append((arguments, kwargs))
        return await original(*arguments, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recorded_spawn)
    result = await service(video_candidate_frames=3, video_selected_frames=2).process(
        source
    )
    assert result.candidate_frame_count == 3
    assert result.selected_frame_count <= 2
    assert len(commands) == 4  # one probe, three sequential extractions
    for command, kwargs in commands:
        assert command[command.index("-protocol_whitelist") + 1] == "file"
        assert command[command.index("-format_whitelist") + 1] == "mov,matroska,webm"
        assert command[command.index("-threads") + 1] == "2"
        assert command[command.index("-enable_drefs") + 1] == "0"
        assert command[command.index("-use_absolute_path") + 1] == "0"
        assert "shell" not in kwargs
        assert kwargs["start_new_session"] is True
    for command, _ in commands[1:]:
        assert command[command.index("-frames:v") + 1] == "1"
        assert "-fs" in command and "-an" in command


@pytest.mark.asyncio
async def test_cancelled_worker_finishes_before_temp_cleanup(
    tmp_path, private_temp, monkeypatch
):
    import threading

    source = make_video(tmp_path / "valid.mp4", duration=0.5)
    entered = threading.Event()
    release = threading.Event()
    original = video._stage_video

    def paused_stage(*arguments):
        entered.set()
        assert release.wait(2)
        return original(*arguments)

    monkeypatch.setattr(video, "_stage_video", paused_stage)
    task = asyncio.create_task(service().process(source))
    async with asyncio.timeout(2):
        while not entered.is_set():
            await asyncio.sleep(0.005)
    task.cancel()
    await asyncio.sleep(0)
    assert list(private_temp.iterdir())
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert list(private_temp.iterdir()) == []


@pytest.mark.asyncio
async def test_vision_preprocessing_failure_cleans_working_directory(
    tmp_path,
    private_temp,
    monkeypatch,
):
    from backend.app.services.vision.exceptions import VisionImageProcessingError

    source = make_video(tmp_path / "valid.mp4", duration=0.5)
    processor = service()

    def reject_frame(*arguments):
        raise VisionImageProcessingError()

    monkeypatch.setattr(processor.preprocessor, "prepare", reject_frame)
    with pytest.raises(VideoInvalidStreamError):
        await processor.process(source)
    assert list(private_temp.iterdir()) == []


@pytest.mark.asyncio
async def test_single_frame_clip_is_not_oversampled(tmp_path):
    source = make_video(tmp_path / "one-frame.mp4", duration=0.125, fps=8)
    result = await service().process(source)
    assert result.candidate_frame_count == 1
    assert result.selected_frame_count == 1


@pytest.mark.asyncio
async def test_conflicting_concurrency_limits_fail_closed():
    video._job_gate(1)
    with pytest.raises(ValueError, match="concurrency limit"):
        video._job_gate(2)
