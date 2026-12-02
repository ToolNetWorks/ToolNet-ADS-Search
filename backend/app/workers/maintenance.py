"""Bounded maintenance worker entrypoint for interrupted jobs and retention."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.core.config import Settings, get_settings
from backend.app.services.collector.lifecycle import (
    InterruptedJobsReport,
    JobLifecycleService,
)
from backend.app.services.collector.retention import (
    RetentionCleanupRequest,
    RetentionReport,
    RetentionService,
)
from backend.app.workers.base import BoundedAsyncWorker


class MaintenanceRunRequest(BaseModel):
    """Explicit bounded run configuration for one maintenance pass."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    detect_stale_jobs: bool = True
    run_retention: bool = True
    dry_run: bool = True
    stale_after_seconds: float = Field(default=300.0, gt=0, le=86400)
    stale_job_limit: int = Field(default=100, ge=1, le=500)
    retention_batch_size: int | None = Field(default=None, ge=1, le=500)
    job_retention_hours: int | None = Field(default=None, ge=1, le=8760)
    revoked_providers: frozenset[str] = Field(default_factory=frozenset)
    enforce_registry_revocations: bool = False
    timeout_seconds: float | None = Field(
        default=None, gt=0, le=300, allow_inf_nan=False
    )

    @model_validator(mode="after")
    def validate_at_least_one_step(self) -> MaintenanceRunRequest:
        if not self.detect_stale_jobs and not self.run_retention:
            raise ValueError(
                "MaintenanceRunRequest requires detect_stale_jobs or run_retention."
            )
        return self


class MaintenanceRunResult(BaseModel):
    """Structured result for one bounded maintenance pass."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    worker_id: str
    started_at: datetime
    completed_at: datetime
    aborted_by_shutdown: bool = False
    interrupted_jobs: InterruptedJobsReport | None = None
    retention_report: RetentionReport | None = None


class MaintenanceWorker(BoundedAsyncWorker):
    """Explicit single-pass maintenance worker (stale-lease detection + retention)."""

    def __init__(
        self,
        *,
        lifecycle_service: JobLifecycleService | None = None,
        retention_service: RetentionService | None = None,
        settings: Settings | None = None,
        worker_id: str = "maintenance-worker-1",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        super().__init__(
            worker_id=worker_id,
            default_worker_id="maintenance-worker-1",
            max_concurrency=1,
            worker_kind="maintenance",
            clock=clock,
        )
        self.lifecycle_service = lifecycle_service or JobLifecycleService(clock=clock)
        self.retention_service = retention_service or RetentionService(
            settings=self.settings, clock=clock
        )

    async def run_once(
        self,
        raw_request: MaintenanceRunRequest | Mapping[str, Any] | None = None,
    ) -> MaintenanceRunResult:
        """Execute one bounded maintenance pass under lock, timeout, and shutdown."""
        request = self._validate_request(raw_request)
        started_at = self._clock()
        self._shutdown_event()

        if self.is_shutting_down:
            return MaintenanceRunResult(
                worker_id=self.worker_id,
                started_at=started_at,
                completed_at=self._clock(),
                aborted_by_shutdown=True,
            )

        timeout_seconds = (
            float(request.timeout_seconds)
            if request.timeout_seconds is not None
            else float(self.settings.job_timeout)
        )

        async with self._semaphore():
            if self.is_shutting_down:
                return MaintenanceRunResult(
                    worker_id=self.worker_id,
                    started_at=started_at,
                    completed_at=self._clock(),
                    aborted_by_shutdown=True,
                )

            interrupted_report, retention_report, aborted = await self._run_tracked(
                self._execute_steps(request),
                timeout_seconds=timeout_seconds,
            )

        return MaintenanceRunResult(
            worker_id=self.worker_id,
            started_at=started_at,
            completed_at=self._clock(),
            aborted_by_shutdown=aborted,
            interrupted_jobs=interrupted_report,
            retention_report=retention_report,
        )

    async def _execute_steps(
        self, request: MaintenanceRunRequest
    ) -> tuple[InterruptedJobsReport | None, RetentionReport | None, bool]:
        interrupted_report: InterruptedJobsReport | None = None
        retention_report: RetentionReport | None = None

        if request.detect_stale_jobs:
            if self.is_shutting_down:
                return None, None, True
            interrupted_report = (
                await self.lifecycle_service.detect_and_mark_interrupted_jobs(
                    stale_after_seconds=request.stale_after_seconds,
                    limit=request.stale_job_limit,
                )
            )

        if request.run_retention:
            if self.is_shutting_down:
                return interrupted_report, None, True
            cleanup_request = RetentionCleanupRequest(
                dry_run=request.dry_run,
                batch_size=request.retention_batch_size,
                job_retention_hours=request.job_retention_hours,
                revoked_providers=request.revoked_providers,
                enforce_registry_revocations=request.enforce_registry_revocations,
            )
            retention_report = await self.retention_service.run_cleanup(cleanup_request)

        return interrupted_report, retention_report, False

    def _validate_request(
        self, raw_request: MaintenanceRunRequest | Mapping[str, Any] | None
    ) -> MaintenanceRunRequest:
        if raw_request is None:
            return MaintenanceRunRequest()
        if isinstance(raw_request, MaintenanceRunRequest):
            return raw_request
        return MaintenanceRunRequest.model_validate(raw_request)
