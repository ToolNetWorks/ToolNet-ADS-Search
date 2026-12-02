from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from backend.app.core.exceptions import (
    ConfigurationError,
    InsufficientCreditsError,
    LiveRequestsDisabledError,
    PermissionDeniedError,
    RateLimitError,
)
from backend.app.models import CollectorJob
from backend.app.providers.gateway import GatewayClient
from backend.app.repositories.ingestion import CollectorJobRepository
from backend.app.services.collector import (
    AdsSynchronizationService,
    CollectorDisabledError,
    CollectorInputError,
    DuplicateCollectorJobError,
    IngestionCounts,
    RetentionCleanupRequest,
    RetentionDisabledError,
    RetentionService,
    SourceStorageDeniedError,
    SyncDisabledError,
    SyncRequest,
)
from backend.app.services.search import SearchService
from backend.app.services.search.local_schemas import UpstreamAccessContext
from backend.app.services.search.schemas import PaginationState
from tests.fixtures.collector import (
    make_collector_settings,
    make_denied_policy,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.gateway import gateway_response


def _fake_session_factory():
    @asynccontextmanager
    async def factory():
        yield MagicMock()

    return factory


def _granted_access(
    *,
    authorized: bool = True,
    remaining_customer_budget: int = 5,
    provider_quota_available: bool = True,
    max_upstream_pages: int = 1,
    actor_scope: str = "unit-test",
) -> UpstreamAccessContext:
    return UpstreamAccessContext(
        authorized=authorized,
        remaining_customer_budget=remaining_customer_budget,
        provider_quota_available=provider_quota_available,
        max_upstream_pages=max_upstream_pages,
        actor_scope=actor_scope,
    )


def test_sync_request_validates_operation_requirements():
    with pytest.raises(ValidationError):
        SyncRequest(operation="sync_keyword")

    with pytest.raises(ValidationError):
        SyncRequest(operation="sync_fanpage")

    with pytest.raises(ValidationError):
        SyncRequest(operation="continue_cursor", keyword="dep")

    with pytest.raises(ValidationError):
        SyncRequest(operation="refresh_known", known_library_ids=["123"])


@pytest.mark.asyncio
async def test_sync_preflight_guards_fail_closed_with_zero_gateway_calls():
    calls: list[httpx.Request] = []
    gateway = GatewayClient(
        make_collector_settings(),
        httpx.MockTransport(lambda req: calls.append(req) or gateway_response([])),
    )
    search_service = SearchService(gateway)

    req_valid = SyncRequest(
        operation="sync_keyword",
        keyword="dep nam",
        upstream_access=_granted_access(),
    )

    with pytest.raises(SyncDisabledError):
        await AdsSynchronizationService(
            settings=make_collector_settings(ads_sync_enabled=False),
            search_service=search_service,
            policy_registry=make_policy_registry(),
        ).synchronize(req_valid)

    with pytest.raises(SyncDisabledError):
        await AdsSynchronizationService(
            settings=make_collector_settings(
                ads_sync_enabled=True, ads_sync_auto_enabled=False
            ),
            search_service=search_service,
            policy_registry=make_policy_registry(),
        ).synchronize(req_valid.model_copy(update={"is_automatic": True}))

    with pytest.raises(CollectorDisabledError):
        await AdsSynchronizationService(
            settings=make_collector_settings(
                ads_sync_enabled=True, collector_enabled=False
            ),
            search_service=search_service,
            policy_registry=make_policy_registry(),
        ).synchronize(req_valid)

    with pytest.raises(LiveRequestsDisabledError):
        await AdsSynchronizationService(
            settings=make_collector_settings(
                ads_sync_enabled=True, ads_live_requests_enabled=False
            ),
            search_service=search_service,
            policy_registry=make_policy_registry(),
        ).synchronize(req_valid)

    enabled_settings = make_collector_settings(
        ads_sync_enabled=True, ads_live_requests_enabled=True
    )
    sync_service = AdsSynchronizationService(
        settings=enabled_settings,
        search_service=search_service,
        policy_registry=make_policy_registry(),
    )

    with pytest.raises(PermissionDeniedError):
        await sync_service.synchronize(
            req_valid.model_copy(
                update={"upstream_access": _granted_access(authorized=False)}
            )
        )

    with pytest.raises(InsufficientCreditsError):
        await sync_service.synchronize(
            req_valid.model_copy(
                update={
                    "upstream_access": _granted_access(remaining_customer_budget=0)
                }
            )
        )

    with pytest.raises(RateLimitError):
        await sync_service.synchronize(
            req_valid.model_copy(
                update={
                    "upstream_access": _granted_access(provider_quota_available=False)
                }
            )
        )

    with pytest.raises(CollectorInputError):
        await sync_service.synchronize(req_valid.model_copy(update={"page_budget": 2}))

    with pytest.raises(SourceStorageDeniedError):
        await AdsSynchronizationService(
            settings=enabled_settings,
            search_service=search_service,
            policy_registry=make_policy_registry(make_denied_policy("toolzerhub")),
        ).synchronize(req_valid)

    with pytest.raises(ConfigurationError):
        await AdsSynchronizationService(
            settings=enabled_settings,
            search_service=None,
            policy_registry=make_policy_registry(),
        ).synchronize(req_valid)

    assert calls == []


@pytest.mark.asyncio
async def test_sync_enforces_one_page_budget_and_non_retryable_failed_key(monkeypatch):
    calls: list[httpx.Request] = []
    ad_payload = make_normalized_ad("ad-sync-1").model_dump(mode="json")
    gateway = GatewayClient(
        make_collector_settings(),
        httpx.MockTransport(
            lambda req: calls.append(req)
            or gateway_response([ad_payload], cursor="next-page-cursor-1")
        ),
    )
    coordinator = MagicMock()

    async def fake_ingest_batch(session, **kwargs):
        from backend.app.services.collector.schemas import BatchResult

        return BatchResult(
            batch_id=uuid4(),
            status="succeeded",
            counts=IngestionCounts(
                records_received=len(kwargs["raw_records"]),
                records_inserted=len(kwargs["raw_records"]),
            ),
            idempotent_replay=False,
        )

    coordinator.ingest_batch = fake_ingest_batch
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    created_job = CollectorJob(
        id=uuid4(),
        provider="toolzerhub",
        operation="sync_keyword",
        status="running",
        started_at=now,
        completed_at=None,
        records_received=0,
        records_inserted=0,
        records_updated=0,
        records_skipped=0,
        idempotency_key="fixed-sync-key",
        deadline_at=now + timedelta(seconds=30),
        page_budget=1,
    )

    async def fake_claim_or_get(self, **kwargs):
        return created_job, True

    async def fake_renew_lease(self, job_id, **_kwargs):
        return created_job

    async def fake_finalize(self, job_id, **kwargs):
        return created_job

    monkeypatch.setattr(CollectorJobRepository, "claim_or_get", fake_claim_or_get)
    monkeypatch.setattr(CollectorJobRepository, "renew_lease", fake_renew_lease)
    monkeypatch.setattr(CollectorJobRepository, "finalize", fake_finalize)

    sync_service = AdsSynchronizationService(
        settings=make_collector_settings(
            ads_sync_enabled=True, ads_live_requests_enabled=True
        ),
        search_service=SearchService(gateway),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        session_factory=_fake_session_factory(),
        coordinator=coordinator,
        clock=lambda: now,
    )

    res = await sync_service.synchronize(
        SyncRequest(
            operation="sync_keyword",
            keyword="dep nam",
            idempotency_key="fixed-sync-key",
            upstream_access=_granted_access(),
        )
    )
    assert res.gateway_requests_made == 1
    assert res.has_more is True
    assert res.next_cursor == "next-page-cursor-1"
    assert res.counts.records_inserted == 1

    # Simulated failed/interrupted job MUST NOT auto-retry upstream or reset idempotency_key.
    failed_job = CollectorJob(
        id=uuid4(),
        provider="toolzerhub",
        operation="sync_keyword",
        status="failed",
        started_at=now,
        completed_at=now,
        records_received=0,
        records_inserted=0,
        records_updated=0,
        records_skipped=0,
        idempotency_key="fixed-sync-key",
        error_code="JOB_INTERRUPTED_STALE_LEASE",
        page_budget=1,
    )

    async def fake_claim_conflict(self, **kwargs):
        return failed_job, False

    monkeypatch.setattr(CollectorJobRepository, "claim_or_get", fake_claim_conflict)

    with pytest.raises(DuplicateCollectorJobError):
        await sync_service.synchronize(
            SyncRequest(
                operation="sync_keyword",
                keyword="dep nam",
                idempotency_key="fixed-sync-key",
                upstream_access=_granted_access(),
            )
        )
    assert len(calls) == 1

    # Replay of a succeeded job returns stored result without hitting Gateway.
    succeeded_job = CollectorJob(
        id=uuid4(),
        provider="toolzerhub",
        operation="continue_cursor",
        status="succeeded",
        started_at=now,
        completed_at=now,
        records_received=2,
        records_inserted=2,
        records_updated=0,
        records_skipped=0,
        idempotency_key="replay-key",
        cursor_context="cursor-2",
        page_budget=1,
    )

    async def fake_claim_succeeded(self, **kwargs):
        return succeeded_job, False

    monkeypatch.setattr(CollectorJobRepository, "claim_or_get", fake_claim_succeeded)
    replay = await sync_service.synchronize(
        SyncRequest(
            operation="continue_cursor",
            keyword="dep nam",
            pagination_state=PaginationState(
                query_fingerprint="a" * 64, next_cursor="cursor-1"
            ),
            idempotency_key="replay-key",
            upstream_access=_granted_access(),
        )
    )
    assert replay.idempotent_replay is True
    assert replay.gateway_requests_made == 0
    assert replay.next_cursor == "cursor-2"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_retention_service_fails_closed_for_destructive_run_when_disabled():
    service = RetentionService(
        settings=make_collector_settings(ads_retention_cleanup_enabled=False),
        policy_registry=make_policy_registry(),
    )
    with pytest.raises(RetentionDisabledError):
        await service.run_cleanup(RetentionCleanupRequest(dry_run=False))
