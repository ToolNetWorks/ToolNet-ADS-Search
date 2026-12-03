"""Production composition root and signal-aware polling for the two worker processes."""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import time
from pathlib import Path

from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging, get_logger
from backend.app.db.session import dispose_search_database
from backend.app.providers.gateway.client import GatewayClient
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.analytics.history.tracking import TrackingRefreshService
from backend.app.services.analytics.scoring.service import AdScoringService
from backend.app.services.collector.ingestion import BatchIngestionCoordinator
from backend.app.services.collector.lifecycle import JobLifecycleService
from backend.app.services.collector.policy import configured_source_policies
from backend.app.services.collector.queue import CollectorQueueService
from backend.app.services.collector.synchronization import (
    AdsSynchronizationService,
    SyncRequest,
)
from backend.app.services.search.service import SearchService


def collector_queue() -> CollectorQueueService:
    settings = get_settings()
    policies = configured_source_policies(settings)
    benchmarks = BenchmarkRegistry()
    if settings.search_database_url is not None:
        from backend.app.services.admin import load_active_benchmark_registry
        from backend.app.db.session import session_transaction
        import asyncio
        try:
            benchmarks = asyncio.run(load_active_benchmark_registry(session_factory=session_transaction))
        except Exception:
            pass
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
    queue = collector_queue()
    tracking = TrackingRefreshService(
        policies,
        AdScoringService(settings=settings, policy_registry=policies),
        synchronization=queue.synchronization,
    )
    lifecycle = JobLifecycleService()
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
        print(await collector_queue().enqueue(request))
        return
    await run(args.operation)


if __name__ == "__main__":
    asyncio.run(main())
