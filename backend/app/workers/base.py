"""Shared bounded async worker primitives (shutdown, signal wiring, timeouts)."""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, TypeVar
from weakref import WeakKeyDictionary

from backend.app.core.logging import get_logger
from backend.app.services.collector.exceptions import CollectorTimeoutError
from backend.app.services.collector.provenance import utc_now

logger = get_logger(__name__)

T = TypeVar("T")


class BoundedAsyncWorker:
    """Shared lifecycle, semaphore, timeout, and graceful-shutdown base class."""

    def __init__(
        self,
        *,
        worker_id: str,
        default_worker_id: str,
        max_concurrency: int,
        worker_kind: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1.")
        self.worker_id = worker_id.strip() or default_worker_id
        self.max_concurrency = max_concurrency
        self._worker_kind = worker_kind
        self._clock = clock or utc_now
        self._semaphores: WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Semaphore
        ] = WeakKeyDictionary()
        self._shutdown_events: WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Event
        ] = WeakKeyDictionary()
        self._shutdown_requested = False
        self._active_tasks: set[asyncio.Task[Any]] = set()

    @property
    def is_shutting_down(self) -> bool:
        """Whether graceful shutdown has been requested for this worker."""
        if self._shutdown_requested:
            return True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        event = self._shutdown_events.get(loop)
        return event.is_set() if event is not None else False

    def request_shutdown(self) -> None:
        """Signal the worker to stop launching new work cleanly."""
        self._shutdown_requested = True
        for event in list(self._shutdown_events.values()):
            event.set()
        logger.info(
            "worker.shutdown_requested",
            worker_kind=self._worker_kind,
            worker_id=self.worker_id,
        )

    def reset_shutdown(self) -> None:
        """Clear shutdown state before another explicit worker invocation."""
        self._shutdown_requested = False
        for event in list(self._shutdown_events.values()):
            event.clear()

    def install_signal_handlers(
        self, loop: asyncio.AbstractEventLoop | None = None
    ) -> None:
        """Opt-in helper for CLI scripts to wire SIGINT/SIGTERM to request_shutdown."""
        target_loop = loop or asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                target_loop.add_signal_handler(sig, self.request_shutdown)
            except (NotImplementedError, RuntimeError):
                continue

    async def shutdown(self, *, grace_seconds: float = 5.0) -> int:
        """Request shutdown and wait up to grace_seconds for active tasks."""
        self.request_shutdown()
        pending = [task for task in list(self._active_tasks) if not task.done()]
        if not pending:
            return 0

        _, still_running = await asyncio.wait(pending, timeout=max(0.0, grace_seconds))
        if not still_running:
            return 0

        for task in still_running:
            task.cancel()
        await asyncio.gather(*still_running, return_exceptions=True)
        return len(still_running)

    async def _run_tracked(
        self,
        awaitable: Awaitable[T],
        *,
        timeout_seconds: float,
    ) -> T:
        task: asyncio.Task[T] = asyncio.create_task(self._await_coro(awaitable))
        self._active_tasks.add(task)
        timeout_cm: asyncio.Timeout | None = None
        try:
            async with asyncio.timeout(timeout_seconds) as timeout_cm:
                return await task
        except TimeoutError as exc:
            await self._cancel_task_cleanly(task)
            raise CollectorTimeoutError() from exc
        except asyncio.CancelledError:
            await self._cancel_task_cleanly(task)
            if timeout_cm is not None and timeout_cm.expired():
                raise CollectorTimeoutError() from None
            raise
        finally:
            self._active_tasks.discard(task)

    async def _await_coro(self, awaitable: Awaitable[T]) -> T:
        return await awaitable

    async def _cancel_task_cleanly(self, task: asyncio.Task[Any]) -> None:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        semaphore = self._semaphores.get(loop)
        if semaphore is None:
            semaphore = asyncio.Semaphore(self.max_concurrency)
            self._semaphores[loop] = semaphore
        return semaphore

    def _shutdown_event(self) -> asyncio.Event:
        loop = asyncio.get_running_loop()
        event = self._shutdown_events.get(loop)
        if event is None:
            event = asyncio.Event()
            if self._shutdown_requested:
                event.set()
            self._shutdown_events[loop] = event
        return event
