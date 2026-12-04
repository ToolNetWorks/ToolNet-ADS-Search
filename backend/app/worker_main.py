"""Production composition root and signal-aware polling for the two worker processes."""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import time
from pathlib import Path

from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from backend.app.core.config import Settings, get_settings
from backend.app.core.logging import configure_logging, get_logger
from backend.app.db.session import dispose_search_database
from backend.app.providers.gateway.client import GatewayClient
from backend.app.services.admin import load_active_benchmark_registry
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.analytics.history.tracking import TrackingRefreshService
from backend.app.services.analytics.scoring.service import AdScoringService
from backend.app.services.collector.ingestion import BatchIngestionCoordinator
from backend.app.services.collector.lifecycle import JobLifecycleService
from backend.app.services.collector.policy import configured_source_policies
from backend.app.services.collector.queue import CollectorQueueService
from backend.app.services.collector.retention import RetentionService
from backend.app.services.collector.synchronization import (
    AdsSynchronizationService,
    SyncRequest,
)
from backend.app.services.search.service import SearchService
from backend.app.workers.maintenance import MaintenanceRunRequest, MaintenanceWorker


async def _worker_benchmarks(settings: Settings) -> BenchmarkRegistry:
    if settings.search_database_url is None:
        return BenchmarkRegistry()
    try:
        return await load_active_benchmark_registry()
    except (OperationalError, PoolTimeoutError, OSError) as exc:
        get_logger(__name__).warning("worker_benchmarks_unavailable", error_type=type(exc).__name__)
        return BenchmarkRegistry()


async def collector_queue() -> CollectorQueueService:
    settings = get_settings()
    policies = configured_source_policies(settings)
    benchmarks = await _worker_benchmarks(settings)
    return CollectorQueueService(
        settings.collector_queue_dir,
        AdsSynchronizationService(
            settings=settings,
            search_service=SearchService(GatewayClient(settings)),
            policy_registry=policies,
            coordinator=BatchIngestionCoordinator(policy_registry=policies, benchmarks=benchmarks),
        ),
    )


async def run(kind: str) -> None:
    settings = get_settings()
    configure_logging()
    logger = get_logger(__name__)
    policies = configured_source_policies(settings)
    queue = await collector_queue()
    tracking = TrackingRefreshService(
        policies,
        AdScoringService(settings=settings, policy_registry=policies),
        synchronization=queue.synchronization,
    )
    lifecycle = JobLifecycleService()
    maintenance = MaintenanceWorker(
        lifecycle_service=lifecycle,
        retention_service=RetentionService(settings=settings, policy_registry=policies),
        settings=settings,
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    heartbeat = Path(f"/tmp/ads-search-{kind}.json")
    last_successful_run_at: float | None = None
    logger.info(
        "worker_started", worker=kind, source_grants=len(policies.storable_providers())
    )
    try:
        while not stop.is_set():
            async with asyncio.timeout(settings.job_timeout):
                if kind == "collector":
                    await lifecycle.detect_and_mark_interrupted_jobs(limit=25)
                    outcome = await queue.run_once()
                    if not policies.storable_providers():
                        outcome["status"] = "blocked_source_policy"
                else:
                    if settings.ads_retention_cleanup_enabled:
                        result = await maintenance.run_once(MaintenanceRunRequest(
                            detect_stale_jobs=False, dry_run=False,
                        ))
                        logger.info("retention_pass", report=result.retention_report.model_dump(mode="json")
                                    if result.retention_report else None)
                    outcome = await tracking.run_once()
            refresh_failed = outcome.get("refresh_status") in {
                "failed",
                "quota_exhausted",
            }
            if (
                outcome.get("status") not in {"failed", "blocked_source_policy"}
                and not refresh_failed
            ):
                last_successful_run_at = time.time()
            heartbeat.write_text(
                json.dumps(
                    {
                        "at": time.time(),
                        "last_successful_run_at": last_successful_run_at,
                        "worker": kind,
                        **outcome,
                    }
                )
            )
            logger.info("worker_pass", worker=kind, **outcome)
            try:
                await asyncio.wait_for(
                    stop.wait(), timeout=settings.worker_poll_seconds
                )
            except TimeoutError:
                continue
    finally:
        heartbeat.unlink(missing_ok=True)
        await dispose_search_database()
        logger.info("worker_stopped", worker=kind)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("collector", "tracker", "enqueue"))
    parser.add_argument("--file", type=Path)
    args = parser.parse_args()
    if args.operation == "enqueue":
        if args.file is None:
            parser.error("enqueue requires --file")
        request = SyncRequest.model_validate_json(args.file.read_text())
        queue = await collector_queue()
        print(await queue.enqueue(request))
        return
    await run(args.operation)


if __name__ == "__main__":
    asyncio.run(main())
