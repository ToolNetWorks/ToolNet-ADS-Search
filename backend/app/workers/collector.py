"""Bounded collector synchronization worker entrypoint (Services-only, no daemons)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import ToolNetError
from backend.app.services.collector.exceptions import CollectorInputError
from backend.app.services.collector.lifecycle import JobDescriptor, JobLifecycleService
from backend.app.services.collector.synchronization import (
    AdsSynchronizationService,
    SyncOperation,
    SyncRequest,
    SyncResult,
)
from backend.app.workers.base import BoundedAsyncWorker

_DEFAULT_WORKER_MAX_BATCH = 50


class WorkerItemResult(BaseModel):
    """Structured outcome for a single bounded worker execution item."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    index: int = Field(ge=0)
    operation: SyncOperation
    succeeded: bool
    job_id: UUID | None = None
    idempotency_key: str | None = None
    error_code: str | None = None
    result: SyncResult | None = None


class WorkerBatchSummary(BaseModel):
    """Aggregate summary for one bounded collector worker batch run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    worker_id: str
    started_at: datetime
    completed_at: datetime
    requested_count: int = Field(ge=0)
    processed_count: int = Field(ge=0)
    succeeded_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    stopped_by_shutdown: bool = False
    outcomes: list[WorkerItemResult] = Field(default_factory=list)


class CollectorSyncWorker(BoundedAsyncWorker):
    """Explicit, bounded async runner for demand-driven ADS synchronization."""

    def __init__(
        self,
        *,
        synchronization_service: AdsSynchronizationService | None = None,
        lifecycle_service: JobLifecycleService | None = None,
        settings: Settings | None = None,
        worker_id: str = "collector-worker-1",
        max_concurrency: int | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        configured_concurrency = (
            max_concurrency
            if max_concurrency is not None
            else self.settings.worker_concurrency
        )
        super().__init__(
            worker_id=worker_id,
            default_worker_id="collector-worker-1",
            max_concurrency=configured_concurrency,
            worker_kind="collector",
            clock=clock,
        )
        self.synchronization_service = (
            synchronization_service or AdsSynchronizationService(settings=self.settings)
        )
        self.lifecycle_service = lifecycle_service or JobLifecycleService(clock=clock)

    def validate_sync_request(
        self, raw_request: SyncRequest | Mapping[str, Any]
    ) -> SyncRequest:
        """Validate job input and normalize default worker ownership."""
        request = (
            raw_request
            if isinstance(raw_request, SyncRequest)
            else SyncRequest.model_validate(raw_request)
        )
        if request.worker_id is None:
            return request.model_copy(update={"worker_id": self.worker_id})
        return request

    async def claim_queued_job(
        self,
        *,
        lease_seconds: float = 180.0,
        job_id: UUID | None = None,
        operations: Sequence[str] | None = None,
    ) -> JobDescriptor | None:
        """Claim one queued job atomically if shutdown has not been requested."""
        if self.is_shutting_down:
            return None
        return await self.lifecycle_service.claim_queued_job(
            worker_id=self.worker_id,
            lease_seconds=lease_seconds,
            job_id=job_id,
            operations=operations,
        )

    async def run_sync(
        self,
        raw_request: SyncRequest | Mapping[str, Any],
        *,
        timeout_seconds: float | None = None,
    ) -> SyncResult:
        """Run one validated synchronization job under worker concurrency and timeout."""
        if self.is_shutting_down:
            raise asyncio.CancelledError("Collector worker is shutting down.")

        request = self.validate_sync_request(raw_request)
        effective_timeout = self._resolve_timeout(request, timeout_seconds)
        semaphore = self._semaphore()
        self._shutdown_event()

        async with semaphore:
            if self.is_shutting_down:
                raise asyncio.CancelledError("Collector worker is shutting down.")
            return await self._run_tracked(
                self.synchronization_service.synchronize(request),
                timeout_seconds=effective_timeout,
            )

    async def execute_claimed_job(
        self,
        claimed_job: JobDescriptor,
        raw_request: SyncRequest | Mapping[str, Any],
        *,
        timeout_seconds: float | None = None,
    ) -> SyncResult:
        """Execute a previously claimed queued job with strict identity checks."""
        request = self.validate_sync_request(raw_request)
        if request.provider != claimed_job.provider:
            raise CollectorInputError()
        if request.operation != claimed_job.operation:
            raise CollectorInputError()
        if (
            request.idempotency_key is not None
            and request.idempotency_key != claimed_job.idempotency_key
        ):
            raise CollectorInputError()

        bound_request = request.model_copy(
            update={
                "queued_job_id": claimed_job.job_id,
                "worker_id": claimed_job.worker_id or self.worker_id,
                "idempotency_key": claimed_job.idempotency_key,
                "claimed_heartbeat_at": claimed_job.heartbeat_at,
            }
        )
        return await self.run_sync(bound_request, timeout_seconds=timeout_seconds)

    async def run_batch(
        self,
        requests: Sequence[SyncRequest | Mapping[str, Any]],
        *,
        max_jobs: int = 10,
        timeout_seconds: float | None = None,
        stop_on_error: bool = False,
    ) -> WorkerBatchSummary:
        """Execute a bounded batch of validated sync jobs with bounded concurrency."""
        if max_jobs < 1 or max_jobs > _DEFAULT_WORKER_MAX_BATCH:
            raise ValueError(
                f"max_jobs must be between 1 and {_DEFAULT_WORKER_MAX_BATCH}."
            )

        started_at = self._clock()
        self._shutdown_event()
        bounded_inputs = list(requests[:max_jobs])
        validated: list[SyncRequest] = [
            self.validate_sync_request(item) for item in bounded_inputs
        ]

        outcomes: list[WorkerItemResult] = []
        stopped_by_shutdown = False
        first_error: BaseException | None = None
        next_index = 0
        semaphore = self._semaphore()

        async def _worker_loop() -> None:
            nonlocal next_index, stopped_by_shutdown, first_error
            while next_index < len(validated):
                if self.is_shutting_down:
                    stopped_by_shutdown = True
                    return
                if first_error is not None and stop_on_error:
                    return
                index = next_index
                next_index += 1
                req = validated[index]

                async with semaphore:
                    if self.is_shutting_down:
                        stopped_by_shutdown = True
                        return
                    if first_error is not None and stop_on_error:
                        return
                    effective_timeout = self._resolve_timeout(req, timeout_seconds)
                    try:
                        sync_result = await self._run_tracked(
                            self.synchronization_service.synchronize(req),
                            timeout_seconds=effective_timeout,
                        )
                    except asyncio.CancelledError:
                        if self.is_shutting_down:
                            stopped_by_shutdown = True
                            return
                        raise
                    except ToolNetError as exc:
                        outcomes.append(
                            WorkerItemResult(
                                index=index,
                                operation=req.operation,
                                succeeded=False,
                                idempotency_key=req.idempotency_key,
                                error_code=exc.code,
                            )
                        )
                        if stop_on_error and first_error is None:
                            first_error = exc
                            return
                        continue

                    outcomes.append(
                        WorkerItemResult(
                            index=index,
                            operation=req.operation,
                            succeeded=True,
                            job_id=sync_result.job_id,
                            idempotency_key=sync_result.idempotency_key,
                            result=sync_result,
                        )
                    )

        if validated:
            slot_count = min(self.max_concurrency, len(validated))
            await asyncio.gather(*(_worker_loop() for _ in range(slot_count)))
            if first_error is not None and stop_on_error:
                raise first_error

        outcomes.sort(key=lambda item: item.index)
        completed_at = self._clock()
        succeeded_count = sum(1 for item in outcomes if item.succeeded)
        failed_count = sum(1 for item in outcomes if not item.succeeded)
        return WorkerBatchSummary(
            worker_id=self.worker_id,
            started_at=started_at,
            completed_at=completed_at,
            requested_count=len(bounded_inputs),
            processed_count=len(outcomes),
            succeeded_count=succeeded_count,
            failed_count=failed_count,
            stopped_by_shutdown=stopped_by_shutdown,
            outcomes=outcomes,
        )

    def _resolve_timeout(
        self, request: SyncRequest, override_timeout: float | None
    ) -> float:
        if override_timeout is not None:
            if override_timeout <= 0 or override_timeout > 300:
                raise ValueError("timeout_seconds must be within (0, 300].")
            return float(override_timeout)
        if request.timeout_seconds is not None:
            return float(request.timeout_seconds)
        return float(min(self.settings.job_timeout, self.settings.collector_job_timeout))
