import asyncio
import os
import sys
from pathlib import Path

import pytest

from backend.app.services.media import _runtime
from backend.app.services.media.exceptions import (
    VideoDependencyError,
    VideoInvalidStreamError,
    VideoOutputLimitError,
)


@pytest.mark.asyncio
async def test_subprocess_failure_has_no_raw_stderr_or_input_path():
    with pytest.raises(VideoInvalidStreamError) as error:
        await _runtime.run_process(
            [
                sys.executable,
                "-c",
                "import sys; sys.stderr.write('PRIVATE'); sys.exit(1)",
            ]
        )
    assert "PRIVATE" not in str(error.value)


@pytest.mark.asyncio
async def test_missing_executable_is_actionable():
    with pytest.raises(VideoDependencyError):
        await _runtime.run_process(["/nonexistent/toolnet-ffprobe"])


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
async def test_unbounded_subprocess_output_is_killed(stream):
    with pytest.raises(VideoOutputLimitError):
        await _runtime.run_process(
            [
                sys.executable,
                "-c",
                f"import sys; sys.{stream}.write('x' * 200000); sys.{stream}.flush()",
            ],
            stdout_limit=1024,
        )


@pytest.mark.asyncio
async def test_cancelled_process_is_reaped_even_during_startup(monkeypatch):
    original = asyncio.create_subprocess_exec
    spawned = asyncio.Event()
    release = asyncio.Event()
    processes = []

    async def delayed_spawn(*arguments, **kwargs):
        process = await original(*arguments, **kwargs)
        processes.append(process)
        spawned.set()
        await release.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed_spawn)
    task = asyncio.create_task(
        _runtime.run_process(
            [
                sys.executable,
                "-c",
                "import time; time.sleep(60)",
            ]
        )
    )
    await asyncio.wait_for(spawned.wait(), 2)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert processes[0].returncode is not None
    with pytest.raises(ProcessLookupError):
        os.kill(processes[0].pid, 0)


@pytest.mark.asyncio
async def test_process_group_kills_descendants(tmp_path):
    marker = tmp_path / "child.pid"
    code = (
        "import subprocess,sys,time; from pathlib import Path; "
        "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        "Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(60)"
    )
    task = asyncio.create_task(
        _runtime.run_process([sys.executable, "-c", code, str(marker)])
    )
    async with asyncio.timeout(3):
        while not marker.exists():
            await asyncio.sleep(0.005)
    child_pid = int(marker.read_text())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # A grandchild can briefly be a zombie until PID 1 reaps it; it must not run.
    status = Path(f"/proc/{child_pid}/status")
    try:
        state = status.read_text()
    except (FileNotFoundError, ProcessLookupError):
        # PID 1 may reap the child before opening or while reading /proc.
        return
    assert "State:\tZ" in state
