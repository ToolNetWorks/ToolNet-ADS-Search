from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.exceptions import (
    DatabaseError,
    LiveRequestsDisabledError,
)
from backend.app.models import CollectorJob
from backend.app.providers.gateway import (
    GatewayBusyError,
    GatewayClient,
    GatewayQuotaExceededError,
    GatewayResponseError,
    GatewayUnavailableError,
)
from backend.app.schemas.search import SearchQuery
from backend.app.services.collector import (
    CollectionRequest,
    CollectorDisabledError,
    CollectorInputError,
    CollectorService,
    CollectorTimeoutError,
    IngestAdsRequest,
    IngestSearchRequest,
    SourceStorageDeniedError,
)
from backend.app.services.collector.schemas import BatchResult, IngestionCounts
from backend.app.services.search import SearchService
from backend.app.services.search.schemas import SearchResponse
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.gateway import gateway_response


def _fake_session_factory(events: list[str] | None = None):
    @asynccontextmanager
    async def factory():
        if events is not None:
            events.append("tx_enter")
        session = MagicMock()
        try:
            yield session
        finally:
            if events is not None:
                events.append("tx_exit")

    return factory


def _make_job(*, status: str = "running", started_at: datetime | None = None) -> CollectorJob:
    ts = started_at or datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    return CollectorJob(
        id=uuid4(),
        provider="toolzerhub",
        operation="search",
        status=status,
        started_at=ts,
        completed_at=None if status in {"queued", "running"} else ts,
        records_received=0,
        records_inserted=0,
        records_updated=0,
        records_skipped=0,
        idempotency_key="job-key-1",
    )


@pytest.mark.asyncio
async def test_collector_disabled_fails_closed_for_both_modes():
    service = CollectorService(
        settings=make_collector_settings(collector_enabled=False),
        policy_registry=make_policy_registry(),
    )
    with pytest.raises(CollectorDisabledError):
        await service.collect_query(CollectionRequest(query=SearchQuery(keyword="dep")))
    with pytest.raises(CollectorDisabledError):
        await service.ingest_ads(
            IngestAdsRequest(ads=[make_normalized_ad()], provider="toolzerhub")
        )


@pytest.mark.asyncio
async def test_collector_offline_refuses_real_gateway_transport():
    real_gateway = GatewayClient(
        make_collector_settings(
            collector_enabled=True,
            collector_live_requests_enabled=False,
            ads_live_requests_enabled=False,
        ),
        transport=None,
    )
    service = CollectorService(
        settings=make_collector_settings(
            collector_enabled=True,
            collector_live_requests_enabled=False,
            ads_live_requests_enabled=False,
        ),
        search_service=SearchService(real_gateway),
        policy_registry=make_policy_registry(),
    )
    with pytest.raises(LiveRequestsDisabledError):
        await service.collect_query(CollectionRequest(query=SearchQuery(keyword="dep")))


@pytest.mark.asyncio
async def test_collector_enforces_source_policy_and_page_budget():
    calls = []
    gateway = GatewayClient(
        make_collector_settings(),
        httpx.MockTransport(lambda req: calls.append(req) or gateway_response([])),
    )
    service_denied = CollectorService(
        settings=make_collector_settings(),
        search_service=SearchService(gateway),
    )
    with pytest.raises(SourceStorageDeniedError):
        await service_denied.collect_query(
            CollectionRequest(query=SearchQuery(keyword="dep"))
        )
    assert calls == []

    service_budget = CollectorService(
        settings=make_collector_settings(collector_max_pages_per_job=1),
        search_service=SearchService(gateway),
        policy_registry=make_policy_registry(),
    )
    with pytest.raises(CollectorInputError):
        await service_budget.collect_query(
            CollectionRequest(query=SearchQuery(keyword="dep"), max_pages=2)
        )
    assert calls == []


@pytest.mark.asyncio
async def test_mode_b_never_holds_db_transaction_during_http_and_caps_one_page(
    monkeypatch,
):
    events: list[str] = []
    job = _make_job()
    claim_mock = AsyncMock(return_value=(job, True))
    finalize_mock = AsyncMock(return_value=job)
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.claim_or_get",
        claim_mock,
    )
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.finalize",
        finalize_mock,
    )

    coordinator = MagicMock()
    coordinator.ingest_batch = AsyncMock(
        return_value=BatchResult(
            batch_id=uuid4(),
            status="succeeded",
            counts=IngestionCounts(
                records_received=1,
                records_inserted=1,
                observations_inserted=1,
            ),
        )
    )

    ad_payload = make_normalized_ad("555").model_dump()
    gateway_calls = []

    def handler(request):
        events.append("http_call")
        gateway_calls.append(request.url.path)
        return gateway_response([ad_payload], cursor="next-cursor-ignored")

    gateway = GatewayClient(
        make_collector_settings(),
        httpx.MockTransport(handler),
    )
    service = CollectorService(
        settings=make_collector_settings(),
        search_service=SearchService(gateway),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        session_factory=_fake_session_factory(events),
        coordinator=coordinator,
    )

    result = await service.collect_query(
        CollectionRequest(query=SearchQuery(keyword="binh giu nhiet"))
    )

    assert gateway_calls == ["/api/v1/ads/search"]
    assert result.gateway_requests_made == 1
    assert result.status == "succeeded"
    assert result.counts.records_inserted == 1
    # TX 1 enters & exits BEFORE http_call; TX 2 enters & exits AFTER http_call.
    assert events == ["tx_enter", "tx_exit", "http_call", "tx_enter", "tx_exit"]


@pytest.mark.asyncio
async def test_mode_a_ingest_search_response_generates_zero_gateway_requests(
    monkeypatch,
):
    job = _make_job()
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.claim_or_get",
        AsyncMock(return_value=(job, True)),
    )
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.finalize",
        AsyncMock(return_value=job),
    )
    coordinator = MagicMock()
    coordinator.ingest_batch = AsyncMock(
        return_value=BatchResult(
            batch_id=uuid4(),
            status="succeeded",
            counts=IngestionCounts(records_received=1, records_inserted=1),
        )
    )

    # Even with search_service=None and live requests disabled, Mode A works.
    service = CollectorService(
        settings=make_collector_settings(
            collector_live_requests_enabled=False,
            ads_live_requests_enabled=False,
        ),
        search_service=None,
        policy_registry=make_policy_registry(),
        session_factory=_fake_session_factory(),
        coordinator=coordinator,
    )
    search_resp = SearchResponse.model_validate(
        {
            "success": True,
            "provider": "toolzerhub",
            "cache": "hit",
            "data": {
                "schema_version": "1.0",
                "provider": "toolzerhub",
                "count": 1,
                "items": [make_normalized_ad("777").model_dump()],
                "has_next_page": False,
                "pagination": {
                    "query_fingerprint": "a" * 64,
                    "next_cursor": None,
                    "seen_library_ids": [],
                },
            },
        }
    )

    result = await service.ingest_search_response(
        IngestSearchRequest(response=search_resp)
    )
    assert result.gateway_requests_made == 0
    assert result.cache_state == "hit"
    assert result.counts.records_inserted == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "error_code", "expected_exc"),
    [
        (429, "QUOTA_EXCEEDED", GatewayQuotaExceededError),
        (409, "CACHE_BUSY", GatewayBusyError),
        (503, "PROVIDER_UNAVAILABLE", GatewayUnavailableError),
        (200, None, GatewayResponseError),
    ],
)
async def test_gateway_errors_finalize_job_failed_without_retry_or_secret_leak(
    monkeypatch, caplog, status_code, error_code, expected_exc
):
    job = _make_job()
    finalize_mock = AsyncMock(return_value=job)
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.claim_or_get",
        AsyncMock(return_value=(job, True)),
    )
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.finalize",
        finalize_mock,
    )

    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if status_code == 200:
            return httpx.Response(200, json={"success": True, "data": "corrupt"})
        return httpx.Response(
            status_code,
            json={
                "success": False,
                "error": {
                    "code": error_code,
                    "message": "RAW_SENSITIVE_UPSTREAM_BODY",
                },
            },
        )

    gateway = GatewayClient(
        make_collector_settings(),
        httpx.MockTransport(handler),
    )
    service = CollectorService(
        settings=make_collector_settings(),
        search_service=SearchService(gateway),
        policy_registry=make_policy_registry(),
        session_factory=_fake_session_factory(),
    )

    with pytest.raises(expected_exc):
        await service.collect_query(CollectionRequest(query=SearchQuery(keyword="dep")))

    assert calls == 1  # Never retries POST on error.
    assert finalize_mock.await_count == 1
    assert finalize_mock.await_args.kwargs["status"] == "failed"
    assert "RAW_SENSITIVE_UPSTREAM_BODY" not in caplog.text
    assert "offline-test-key" not in caplog.text


@pytest.mark.asyncio
async def test_timeout_and_cancellation_update_job_lifecycle_cleanly(monkeypatch):
    job = _make_job()
    finalize_mock = AsyncMock(return_value=job)
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.claim_or_get",
        AsyncMock(return_value=(job, True)),
    )
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.finalize",
        finalize_mock,
    )

    async def slow_search(query):
        await asyncio.sleep(5)

    search_service = SearchService(
        GatewayClient(make_collector_settings(), httpx.MockTransport(lambda r: gateway_response([])))
    )
    search_service.search = slow_search  # type: ignore[method-assign]

    service_timeout = CollectorService(
        settings=make_collector_settings(collector_job_timeout=0.05),
        search_service=search_service,
        policy_registry=make_policy_registry(),
        session_factory=_fake_session_factory(),
    )
    with pytest.raises(CollectorTimeoutError):
        await service_timeout.collect_query(
            CollectionRequest(query=SearchQuery(keyword="dep"))
        )
    assert finalize_mock.await_args.kwargs["status"] == "failed"
    assert finalize_mock.await_args.kwargs["error_code"] == "COLLECTOR_TIMEOUT"

    finalize_mock.reset_mock()
    started = asyncio.Event()

    async def cancellable_search(query):
        started.set()
        await asyncio.sleep(5)

    search_service.search = cancellable_search  # type: ignore[method-assign]
    service_cancel = CollectorService(
        settings=make_collector_settings(collector_job_timeout=10.0),
        search_service=search_service,
        policy_registry=make_policy_registry(),
        session_factory=_fake_session_factory(),
    )
    task = asyncio.create_task(
        service_cancel.collect_query(
            CollectionRequest(query=SearchQuery(keyword="dep"))
        )
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finalize_mock.await_args.kwargs["status"] == "cancelled"
    assert finalize_mock.await_args.kwargs["error_code"] == "COLLECTOR_CANCELLED"


@pytest.mark.asyncio
async def test_database_error_during_batch_marks_job_failed(monkeypatch):
    job = _make_job()
    finalize_mock = AsyncMock(return_value=job)
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.claim_or_get",
        AsyncMock(return_value=(job, True)),
    )
    monkeypatch.setattr(
        "backend.app.repositories.ingestion.CollectorJobRepository.finalize",
        finalize_mock,
    )
    coordinator = MagicMock()
    coordinator.ingest_batch = AsyncMock(side_effect=SQLAlchemyError("db fail"))

    service = CollectorService(
        settings=make_collector_settings(),
        policy_registry=make_policy_registry(),
        session_factory=_fake_session_factory(),
        coordinator=coordinator,
    )
    with pytest.raises(DatabaseError):
        await service.ingest_ads(
            IngestAdsRequest(ads=[make_normalized_ad()], provider="toolzerhub")
        )
    assert finalize_mock.await_args.kwargs["status"] == "failed"
    assert finalize_mock.await_args.kwargs["error_code"] == DatabaseError.code
