"""Bounded, cancellable local work shared by probe, extraction and orchestration."""

import asyncio
import os
import signal
from collections.abc import Callable
from contextlib import suppress
from typing import Literal, TypeVar

from backend.app.services.media.exceptions import (
    VideoDependencyError,
    VideoInvalidStreamError,
    VideoOutputLimitError,
)

T = TypeVar("T")
LOCAL_INPUT_OPTIONS = (
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,matroska,webm",
    "-probesize",
    "1048576",
    "-analyzeduration",
    "5000000",
    "-max_alloc",
    "67108864",
)


def demuxer_options(container: Literal["mov", "webm"]) -> tuple[str, ...]:
    if container == "mov":
        return ("-enable_drefs", "0", "-use_absolute_path", "0")
    return ()


async def finish(task: asyncio.Task[T]) -> T:
    """Join cleanup even if the caller is cancelled again while cleaning up."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()


async def run_sync(function: Callable[[], T]) -> T:
    # Joining matters: TemporaryDirectory must outlive a worker using its files.
    task = asyncio.create_task(asyncio.to_thread(function))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with suppress(Exception):
            await finish(task)
        raise


async def _read_bounded(reader: asyncio.StreamReader, maximum: int) -> bytes:
    output = bytearray()
    while chunk := await reader.read(8192):
        output.extend(chunk)
        if len(output) > maximum:
            raise VideoOutputLimitError()
    return bytes(output)


async def _kill_and_reap(process: asyncio.subprocess.Process) -> None:
    try:
        # Kill the session's process group, including unexpected descendants.
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    # A pipe transport may pause once its buffer fills. Drain after killing;
    # waiting first can hang forever even though the OS process has exited.
    for stream in (process.stdout, process.stderr):
        if stream is None:
            continue
        while await stream.read(8192):
            pass
    await process.wait()


async def _settle_readers(readers: list[asyncio.Task[bytes]]) -> None:
    await asyncio.gather(*readers, return_exceptions=True)


async def run_process(arguments: list[str], *, stdout_limit: int = 131072) -> bytes:
    spawning = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *arguments,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=16384,
        )
    )
    process: asyncio.subprocess.Process | None = None
    readers: list[asyncio.Task[bytes]] = []
    try:
        # Shield startup so cancellation cannot lose a just-spawned process.
        process = await asyncio.shield(spawning)
        assert process.stdout is not None and process.stderr is not None
        readers = [
            asyncio.create_task(_read_bounded(process.stdout, stdout_limit)),
            asyncio.create_task(_read_bounded(process.stderr, 65536)),
        ]
        output, _ = await asyncio.gather(*readers)
        if await process.wait() != 0:
            raise VideoInvalidStreamError()
        return output
    except OSError:
        raise VideoDependencyError() from None
    finally:
        if process is None:
            try:
                process = await finish(spawning)
            except OSError:
                pass
        for reader in readers:
            reader.cancel()
        if readers:
            await finish(asyncio.create_task(_settle_readers(readers)))
        if process is not None:
            await finish(asyncio.create_task(_kill_and_reap(process)))
