from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.app.services.collector.exceptions import SourceStorageDeniedError
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.collector.queue import CollectorQueueService
from backend.app.services.collector.synchronization import SyncRequest
from tests.fixtures.collector import make_storable_policy


@pytest.mark.asyncio
async def test_collector_queue_is_durable_idempotent_and_policy_guarded(
    tmp_path: Path,
) -> None:
    request = SyncRequest(
        operation="sync_keyword",
        keyword="authorized query",
        idempotency_key="acceptance-001",
    )
    sync = SimpleNamespace(
        policy_registry=SourcePolicyRegistry(), synchronize=AsyncMock()
    )
    queue = CollectorQueueService(tmp_path / "queue", sync)
    with pytest.raises(SourceStorageDeniedError):
        await queue.enqueue(request)

    policy = make_storable_policy("toolzerhub")
    sync.policy_registry = SourcePolicyRegistry({"toolzerhub": policy})
    sync.synchronize.return_value = SimpleNamespace(
        status="succeeded",
        counts=SimpleNamespace(records_inserted=1, records_updated=0),
        gateway_requests_made=1,
    )
    key = await queue.enqueue(request)
    assert key == await queue.enqueue(request)
    assert [p.suffix for p in (tmp_path / "queue").iterdir()] == [".pending"]

    result = await queue.run_once()
    assert result["status"] == "succeeded"
    assert result["gateway_requests"] == 1
    assert len(list((tmp_path / "queue").glob("*.done"))) == 1
    assert await queue.run_once() == {"status": "idle", "processed": 0}
    sync.synchronize.assert_awaited_once_with(request)
