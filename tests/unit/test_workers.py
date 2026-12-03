from __future__ import annotations

import asyncio
import importlib
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError

from backend.app import worker_main
from backend.app.main import create_app
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.collector.exceptions import (
    CollectorInputError,
    CollectorTimeoutError,
)
from backend.app.services.collector.lifecycle import (
    InterruptedJobsReport,
    JobDescriptor,
)
from backend.app.services.collector.retention import RetentionReport
from backend.app.services.collector.schemas import IngestionCounts
from backend.app.services.collector.synchronization import SyncRequest, SyncResult
from backend.app.services.search.local_schemas import UpstreamAccessContext
from backend.app.workers import (
    CollectorSyncWorker,
    MaintenanceRunRequest,
    MaintenanceWorker,
)
from tests.fixtures.collector import make_collector_settings


def _sync_result(req: SyncRequest) -> SyncResult:
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    return SyncResult(
        job_id=req.queued_job_id or uuid4(),
        idempotency_key=req.idempotency_key or "key-1",
        query_fingerprint="a" * 64,
        provider=req.provider,
        operation=req.operation,
        cursor_context=None,
        next_cursor=None,
        has_more=False,
        page_budget=req.page_budget,
        deadline_at=now + timedelta(seconds=30),
        status="succeeded",
        started_at=now,
        completed_at=now,
        counts=IngestionCounts(records_received=1, records_inserted=1),
        gateway_requests_made=1,
    )


@pytest.mark.asyncio
async def test_worker_queue_awaits_configured_benchmarks(monkeypatch):
    settings = make_collector_settings().model_copy(
        update={"search_database_url": SecretStr("mocked-database")}
    )
    registry = BenchmarkRegistry()
    load_registry = AsyncMock(return_value=registry)
    monkeypatch.setattr(worker_main, "get_settings", lambda: settings)
    monkeypatch.setattr(worker_main, "load_active_benchmark_registry", load_registry)

    queue = await worker_main.collector_queue()

    load_registry.assert_awaited_once_with()
    assert queue.synchronization.coordinator.benchmarks is registry


@pytest.mark.asyncio
async def test_importing_workers_and_creating_app_starts_no_background_tasks():
    tasks_before = len(asyncio.all_tasks())
    importlib.import_module("backend.app.workers")
    importlib.import_module("backend.app.workers.collector")
    importlib.import_module("backend.app.workers.maintenance")
    app = create_app()
    tasks_after = len(asyncio.all_tasks())

    assert app is not None
    assert tasks_after == tasks_before


@pytest.mark.asyncio
async def test_collector_worker_enforces_validation_concurrency_and_bounded_batch():
    active = 0
    peak_active = 0
    release = asyncio.Event()

    class _FakeSyncService:
        async def synchronize(self, request: SyncRequest) -> SyncResult:
            nonlocal active, peak_active
            active += 1
            peak_active = max(peak_active, active)
            if peak_active == 2:
                release.set()
            await asyncio.sleep(0.01)
            active -= 1
            return _sync_result(request)

    worker = CollectorSyncWorker(
        synchronization_service=_FakeSyncService(),  # type: ignore[arg-type]
        lifecycle_service=MagicMock(),
        settings=make_collector_settings(worker_concurrency=2),
        worker_id="worker-unit-1",
    )

    with pytest.raises(ValidationError):
        worker.validate_sync_request({"operation": "sync_keyword"})

    with pytest.raises(ValueError):
        await worker.run_batch([], max_jobs=51)

    requests = [
        {
            "operation": "sync_keyword",
            "keyword": f"kw-{idx}",
            "upstream_access": UpstreamAccessContext(authorized=True),
        }
        for idx in range(5)
    ]
    summary = await worker.run_batch(requests, max_jobs=4)

    assert release.is_set()
    assert peak_active == 2
    assert summary.worker_id == "worker-unit-1"
    assert summary.requested_count == 4
    assert summary.processed_count == 4
    assert summary.succeeded_count == 4
    assert summary.failed_count == 0
    assert summary.stopped_by_shutdown is False


@pytest.mark.asyncio
async def test_collector_worker_timeout_and_graceful_shutdown():
    started = asyncio.Event()

    class _SlowSyncService:
        async def synchronize(self, request: SyncRequest) -> SyncResult:
            started.set()
            await asyncio.sleep(5.0)
            return _sync_result(request)

    worker = CollectorSyncWorker(
        synchronization_service=_SlowSyncService(),  # type: ignore[arg-type]
        lifecycle_service=MagicMock(),
        settings=make_collector_settings(),
        worker_id="worker-timeout",
    )
    req = SyncRequest(operation="sync_keyword", keyword="dep")

    with pytest.raises(CollectorTimeoutError):
        await worker.run_sync(req, timeout_seconds=0.05)

    worker.request_shutdown()
    with pytest.raises(asyncio.CancelledError):
        await worker.run_sync(req)

    worker.reset_shutdown()
    started.clear()
    inflight = asyncio.create_task(worker.run_sync(req, timeout_seconds=5.0))
    await started.wait()
    cancelled = await worker.shutdown(grace_seconds=0.02)
    assert cancelled == 1
    with pytest.raises(asyncio.CancelledError):
        await inflight


@pytest.mark.asyncio
async def test_collector_worker_execute_claimed_job_rejects_mismatch():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    called = False

    class _RecordingSyncService:
        async def synchronize(self, request: SyncRequest) -> SyncResult:
            nonlocal called
            called = True
            return _sync_result(request)

    worker = CollectorSyncWorker(
        synchronization_service=_RecordingSyncService(),  # type: ignore[arg-type]
        lifecycle_service=MagicMock(),
        settings=make_collector_settings(),
    )
    claimed = JobDescriptor(
        job_id=uuid4(),
        provider="toolzerhub",
        operation="sync_keyword",
        idempotency_key="job-key-123",
        status="running",
        worker_id="worker-a",
        page_budget=1,
        started_at=now,
        heartbeat_at=now,
        lease_expires_at=now + timedelta(minutes=3),
        counts=IngestionCounts(),
    )

    with pytest.raises(CollectorInputError):
        await worker.execute_claimed_job(
            claimed,
            SyncRequest(operation="sync_fanpage", page_id="123456"),
        )
    assert called is False

    res = await worker.execute_claimed_job(
        claimed,
        SyncRequest(operation="sync_keyword", keyword="dep"),
    )
    assert called is True
    assert res.job_id == claimed.job_id


@pytest.mark.asyncio
async def test_maintenance_worker_validation_shutdown_and_timeout():
    with pytest.raises(ValidationError):
        MaintenanceRunRequest(detect_stale_jobs=False, run_retention=False)

    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    class _FakeLifecycle:
        async def detect_and_mark_interrupted_jobs(self, **_kwargs):
            return InterruptedJobsReport(
                detected_at=now,
                stale_before=now - timedelta(seconds=300),
                recovered_count=1,
                job_ids=[uuid4()],
            )

    class _FakeRetention:
        async def run_cleanup(self, _request):
            return RetentionReport(
                dry_run=True,
                executed_at=now,
                job_completed_before=now - timedelta(hours=72),
                batch_size=100,
                ads_deleted=2,
                mixed_source_ads_quarantined=1,
                sources_quarantined=1,
                creatives_deleted=2,
                creative_urls_cleared=1,
                observations_deleted=2,
                fanpages_deleted=1,
                jobs_deleted=3,
            )

    worker = MaintenanceWorker(
        lifecycle_service=_FakeLifecycle(),  # type: ignore[arg-type]
        retention_service=_FakeRetention(),  # type: ignore[arg-type]
        settings=make_collector_settings(),
    )
    result = await worker.run_once()
    assert result.aborted_by_shutdown is False
    assert result.interrupted_jobs is not None
    assert result.interrupted_jobs.recovered_count == 1
    assert result.retention_report is not None
    assert result.retention_report.ads_deleted == 2

    worker.request_shutdown()
    aborted = await worker.run_once()
    assert aborted.aborted_by_shutdown is True
    assert aborted.interrupted_jobs is None

    class _SlowRetention:
        async def run_cleanup(self, _request):
            await asyncio.sleep(2.0)
            return RetentionReport(
                dry_run=True,
                executed_at=now,
                job_completed_before=now,
                batch_size=100,
                ads_deleted=0,
                mixed_source_ads_quarantined=0,
                sources_quarantined=0,
                creatives_deleted=0,
                creative_urls_cleared=0,
                observations_deleted=0,
                fanpages_deleted=0,
                jobs_deleted=0,
            )

    slow_worker = MaintenanceWorker(
        lifecycle_service=_FakeLifecycle(),  # type: ignore[arg-type]
        retention_service=_SlowRetention(),  # type: ignore[arg-type]
        settings=make_collector_settings(),
    )
    with pytest.raises(CollectorTimeoutError):
        await slow_worker.run_once(MaintenanceRunRequest(timeout_seconds=0.05))
