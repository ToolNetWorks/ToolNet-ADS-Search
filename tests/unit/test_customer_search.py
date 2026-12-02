from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from backend.app.services.search.customer import CustomerSearchService
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.subscriptions.exceptions import (
    UpstreamRefreshQuotaExceededError,
)
from tests.fixtures.collector import make_policy_registry, make_storable_policy
from tests.fixtures.local_search import (
    make_local_first_response,
    make_local_query,
    make_local_search_settings,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["allowed", "replay", "quota", "daily", "disabled"])
async def test_customer_search_only_supplements_after_server_quota_gates(gate):
    query = make_local_query("Dép nam")
    local_result = make_local_first_response([], query=query, evaluated_at=datetime.now(UTC))
    local = SimpleNamespace(
        search=AsyncMock(return_value=local_result),
        policy_registry=make_policy_registry(make_storable_policy()),
        settings=make_local_search_settings(
            ads_live_requests_enabled=gate != "disabled", collector_enabled=True
        ),
    )
    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local, search_service=AsyncMock(), collector_service=AsyncMock()
    )
    orchestrator.search = AsyncMock(return_value=local_result)
    charged = SimpleNamespace(duplicate_replayed=False)
    reservation = SimpleNamespace(duplicate_replayed=gate == "replay")
    subscriptions = SimpleNamespace(consume_customer_quota=AsyncMock(
        side_effect=[charged, UpstreamRefreshQuotaExceededError() if gate == "quota" else reservation]
    ))
    limiter = SimpleNamespace(check_and_consume=AsyncMock(
        return_value=SimpleNamespace(allowed=gate != "daily")
    ))
    actor = SimpleNamespace(tenant_id=uuid4(), user_id=uuid4())
    service = CustomerSearchService(orchestrator, subscriptions, limiter)
    result = await service.search(actor, query, idempotency_key="submission")
    assert orchestrator.search.await_count == (1 if gate == "allowed" else 0)
    assert limiter.check_and_consume.await_count == (1 if gate in {"allowed", "daily"} else 0)
    assert result.items == []
    if gate == "replay":
        assert result.upstream_status == "skipped_duplicate_submission"
