from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import os
import socket
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.app.models import (
    Advertisement,
    AdvertisementObservation,
    AdvertisementSource,
    CollectorJob,
    Creative,
    Domain,
    Fanpage,
    IngestionBatch,
)
from backend.app.providers.gateway import GatewayClient
from backend.app.repositories.ingestion import CollectorJobRepository
from backend.app.services.collector import (
    AdsSynchronizationService,
    CollectorTimeoutError,
    DuplicateCollectorJobError,
    JobLifecycleService,
    RetentionCleanupRequest,
    RetentionService,
    SyncRequest,
)
from backend.app.services.discovery import (
    AdsLibraryService,
    AdsLibraryStatisticsService,
    LibraryQuery,
    StatisticsRequest,
)
from backend.app.services.search import LocalSearchService, SearchService
from backend.app.services.search.local_schemas import LocalSearchFilters
from backend.app.services.search.schemas import PaginationState
from backend.app.workers import (
    CollectorSyncWorker,
    MaintenanceRunRequest,
    MaintenanceWorker,
)
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.gateway import gateway_response
from tests.fixtures.local_search import (
    make_granted_upstream_access,
    make_local_search_settings,
)

POSTGRES_URL = os.environ.get("TASK_06_1_TEST_DATABASE_URL")
_REAL_CONNECT = socket.socket.connect
_REAL_CONNECT_EX = socket.socket.connect_ex
_REAL_CREATE_CONNECTION = socket.create_connection
_REAL_GETADDRINFO = socket.getaddrinfo


def _validate_local_test_url() -> str:
    if not POSTGRES_URL:
        pytest.skip(
            "Set TASK_06_1_TEST_DATABASE_URL for the isolated local PostgreSQL tests."
        )
    try:
        url = make_url(POSTGRES_URL)
        ip = ipaddress.ip_address(url.host or "")
    except ValueError:
        pytest.fail("The PostgreSQL integration-test database must use a loopback IP.")
    if (
        not ip.is_loopback
        or url.drivername != "postgresql+asyncpg"
        or url.database != "toolnet_ads_search_test"
        or url.username != "toolnet_search_test"
    ):
        pytest.fail(
            "Integration tests accept only the isolated ToolNet ADS Search loopback database."
        )
    return POSTGRES_URL


def _assert_loopback(address: object) -> None:
    if not isinstance(address, tuple) or not address:
        raise AssertionError("Integration tests may access loopback PostgreSQL only.")
    try:
        ip = ipaddress.ip_address(address[0])
    except ValueError:
        raise AssertionError("Integration tests may not perform DNS lookups.") from None
    if not ip.is_loopback:
        raise AssertionError("Integration tests may access loopback PostgreSQL only.")


@pytest.fixture
def allow_loopback_pg(monkeypatch: pytest.MonkeyPatch) -> None:
    def connect(sock, address):
        _assert_loopback(address)
        return _REAL_CONNECT(sock, address)

    def connect_ex(sock, address):
        _assert_loopback(address)
        return _REAL_CONNECT_EX(sock, address)

    def create_connection(address, *args, **kwargs):
        _assert_loopback(address)
        return _REAL_CREATE_CONNECTION(address, *args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        _assert_loopback((host,))
        return _REAL_GETADDRINFO(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


class _CleanupTracker:
    def __init__(self) -> None:
        self.lib_prefixes: list[str] = []
        self.page_ids: list[str] = []
        self.job_ids: list[UUID] = []
        self.idempotency_prefixes: list[str] = []
        self.domain_ids: list[UUID] = []


@pytest_asyncio.fixture
async def pg_env(allow_loopback_pg):
    url = _validate_local_test_url()
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"command_timeout": 20, "statement_cache_size": 0},
    )
    session_maker = async_sessionmaker(
        engine, expire_on_commit=False, autoflush=False
    )
    tracker = _CleanupTracker()

    @asynccontextmanager
    async def session_factory():
        async with session_maker.begin() as session:
            yield session

    try:
        yield session_factory, tracker
    finally:
        async with session_maker.begin() as cleanup:
            for prefix in tracker.lib_prefixes:
                await cleanup.execute(
                    delete(Advertisement).where(
                        Advertisement.library_id.like(f"{prefix}%")
                    )
                )
            if tracker.page_ids:
                await cleanup.execute(
                    delete(Fanpage).where(Fanpage.page_id.in_(tracker.page_ids))
                )
            if tracker.job_ids:
                await cleanup.execute(
                    delete(CollectorJob).where(CollectorJob.id.in_(tracker.job_ids))
                )
            for prefix in tracker.idempotency_prefixes:
                await cleanup.execute(
                    delete(CollectorJob).where(
                        CollectorJob.idempotency_key.like(f"{prefix}%")
                    )
                )
            if tracker.domain_ids:
                await cleanup.execute(
                    delete(Domain).where(Domain.id.in_(tracker.domain_ids))
                )
        await engine.dispose()


async def _seed_ad(
    session: AsyncSession,
    *,
    library_id: str,
    page_id: str,
    title: str,
    status: str,
    start_date: date | None,
    first_seen_at: datetime,
    last_seen_at: datetime,
    provider: str = "toolzerhub",
    country_code: str = "VN",
    permission_status: str = "mock_verified",
    retention_policy: str = "until_expiry",
    retention_expires_at: datetime | None = None,
    verified_start_date: date | None = None,
    with_fanpage: bool = True,
    with_creative: bool = True,
) -> Advertisement:
    if with_fanpage:
        session.add(
            Fanpage(
                platform="meta",
                page_id=page_id,
                page_name=f"Page {page_id}",
                first_seen_at=first_seen_at,
                last_seen_at=last_seen_at,
            )
        )
        await session.flush()
    ad = Advertisement(
        platform="meta",
        library_id=library_id,
        page_id=page_id,
        title=title,
        body=f"Body for {title}",
        description="Local test record",
        status=status,
        country_code=country_code,
        language="vi",
        publisher_platforms=["facebook"],
        start_date=start_date,
        first_seen_at=first_seen_at,
        last_seen_at=last_seen_at,
    )
    expires = retention_expires_at or (last_seen_at + timedelta(days=30))
    ad.sources.append(
        AdvertisementSource(
            provider=provider,
            provider_record_id=library_id,
            operation="seed",
            retention_policy=retention_policy,
            retention_expires_at=expires,
            permission_status=permission_status,
            permission_metadata={"scope": "test-only", "policy_reference": "v1"},
            first_seen_at=first_seen_at,
            last_seen_at=last_seen_at,
        )
    )
    if with_creative:
        ad.creatives.append(
            Creative(
                source_provider=provider,
                provider_creative_id=f"{provider}-{library_id}-c1",
                media_type="image",
                media_url_kind="public",
                media_url="https://cdn.example/public/ad.jpg",
                first_seen_at=first_seen_at,
                last_seen_at=last_seen_at,
            )
        )
    if verified_start_date is not None:
        ad.observations.append(
            AdvertisementObservation(
                provider=provider,
                observed_at=last_seen_at,
                is_verified_observation=True,
                status=status,
                start_date=verified_start_date,
                observation_fingerprint=hashlib.sha256(
                    f"{provider}:{library_id}:{verified_start_date.isoformat()}".encode()
                ).hexdigest(),
            )
        )
    session.add(ad)
    await session.flush()
    return ad


@pytest.mark.asyncio
async def test_library_browse_and_statistics_postgres(pg_env):
    session_factory, tracker = pg_env
    prefix = f"t64lib_{uuid4().hex[:8]}_"
    country = "SG"
    tracker.lib_prefixes.append(prefix)
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    today = now.date()

    p_new = f"91{uuid4().hex[:8]}"
    p_old = f"92{uuid4().hex[:8]}"
    p_stopped = f"93{uuid4().hex[:8]}"
    p_unknown = f"94{uuid4().hex[:8]}"
    p_expired = f"95{uuid4().hex[:8]}"
    tracker.page_ids.extend([p_new, p_old, p_stopped, p_unknown, p_expired])

    async with session_factory() as session:
        await _seed_ad(
            session,
            library_id=f"{prefix}new",
            page_id=p_new,
            title="New 5d Sneaker",
            status="active",
            start_date=today - timedelta(days=2),
            verified_start_date=today - timedelta(days=2),
            first_seen_at=now - timedelta(days=2),
            last_seen_at=now,
            country_code=country,
        )
        # Old start_date with recent first_seen_at must NOT enter new_5d!
        await _seed_ad(
            session,
            library_id=f"{prefix}old",
            page_id=p_old,
            title="Old Campaign Seen Today",
            status="active",
            start_date=today - timedelta(days=12),
            verified_start_date=today - timedelta(days=12),
            first_seen_at=now - timedelta(hours=1),
            last_seen_at=now - timedelta(hours=1),
            country_code=country,
        )
        # Unknown status & null start_date must NOT enter new_5d or stopped!
        await _seed_ad(
            session,
            library_id=f"{prefix}unknown",
            page_id=p_unknown,
            title="Unknown Status Ad",
            status="unknown",
            start_date=None,
            first_seen_at=now - timedelta(hours=2),
            last_seen_at=now - timedelta(hours=2),
            country_code=country,
        )
        await _seed_ad(
            session,
            library_id=f"{prefix}stopped",
            page_id=p_stopped,
            title="Stopped Sandal Ad",
            status="inactive",
            start_date=today - timedelta(days=20),
            first_seen_at=now - timedelta(days=20),
            last_seen_at=now - timedelta(hours=3),
            country_code=country,
        )
        await _seed_ad(
            session,
            library_id=f"{prefix}expired",
            page_id=p_expired,
            title="Expired Source Ad",
            status="active",
            start_date=today - timedelta(days=1),
            first_seen_at=now - timedelta(days=1),
            last_seen_at=now,
            country_code=country,
            retention_expires_at=now - timedelta(minutes=5),
        )

    policy_registry = make_policy_registry(make_storable_policy("toolzerhub"))
    local_settings = make_local_search_settings()
    local_search = LocalSearchService(
        settings=local_settings,
        policy_registry=policy_registry,
        session_factory=session_factory,
        clock=lambda: now,
    )
    library = AdsLibraryService(local_search_service=local_search, clock=lambda: now)
    stats_service = AdsLibraryStatisticsService(
        settings=local_settings,
        policy_registry=policy_registry,
        session_factory=session_factory,
        clock=lambda: now,
    )

    # All tab returns 4 valid ads across 2 keyset pages; expired ad is excluded.
    page1 = await library.browse(
        LibraryQuery(
            tab="all", filters=LocalSearchFilters(country=country), page_size=2
        )
    )
    assert page1.returned_count == 2
    assert page1.has_more is True
    assert page1.next_cursor is not None

    page2 = await library.browse(
        LibraryQuery(
            tab="all",
            filters=LocalSearchFilters(country=country),
            page_size=2,
            cursor=page1.next_cursor,
        )
    )
    assert page2.returned_count == 2
    all_ids = [ad.library_id for ad in (*page1.items, *page2.items)]
    assert set(all_ids) == {
        f"{prefix}new",
        f"{prefix}old",
        f"{prefix}unknown",
        f"{prefix}stopped",
    }

    # Empty scope returns empty list without DEMO fallback.
    empty_res = await library.browse(
        LibraryQuery(
            tab="all", filters=LocalSearchFilters(country="ZZ"), page_size=10
        )
    )
    assert empty_res.items == []
    assert empty_res.returned_count == 0
    assert empty_res.has_more is False

    # new_5d includes ONLY real start_date within 5 days (excludes recent first_seen_at + NULL start_date).
    new_res = await library.browse(
        LibraryQuery(
            tab="new_5d", filters=LocalSearchFilters(country=country), page_size=10
        )
    )
    assert [ad.library_id for ad in new_res.items] == [f"{prefix}new"]

    # active vs stopped tabs (stopped excludes unknown).
    active_res = await library.browse(
        LibraryQuery(
            tab="active", filters=LocalSearchFilters(country=country), page_size=10
        )
    )
    assert {ad.library_id for ad in active_res.items} == {
        f"{prefix}new",
        f"{prefix}old",
    }

    stopped_res = await library.browse(
        LibraryQuery(
            tab="stopped", filters=LocalSearchFilters(country=country), page_size=10
        )
    )
    assert [ad.library_id for ad in stopped_res.items] == [f"{prefix}stopped"]

    # Statistics match authorized valid ads in country scope.
    stats = await stats_service.get_statistics(StatisticsRequest(country=country))
    assert stats.total_valid_ads == 4
    assert stats.active_ads == 2
    assert stats.stopped_ads == 1
    assert stats.unknown_status_ads == 1
    assert stats.new_ads_5d == 1
    assert stats.total_creatives >= 4


@pytest.mark.asyncio
async def test_sync_service_cursor_fanpage_refresh_and_idempotency_postgres(pg_env):
    session_factory, tracker = pg_env
    prefix = f"9{uuid4().int % 10**8:08d}"
    idem_prefix = f"idem_{uuid4().hex[:8]}_"
    tracker.lib_prefixes.append(prefix)
    tracker.idempotency_prefixes.append(idem_prefix)
    page_id = f"88{uuid4().int % 10**8:08d}"
    tracker.page_ids.append(page_id)

    now = datetime(2026, 12, 2, 13, 0, tzinfo=UTC)
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.url.path == "/api/v1/ads/search":
            body = req.read().decode("utf-8")
            if "cursor-p1" in body:
                return gateway_response(
                    [
                        make_normalized_ad(
                            f"{prefix}2", page_id=page_id, title="Sync Ad Page 2"
                        ).model_dump(mode="json")
                    ],
                    cursor=None,
                )
            if "Fanpage Ad" in body:
                return gateway_response(
                    [
                        make_normalized_ad(
                            f"{prefix}3", page_id=page_id, title="Fanpage Ad Refreshed"
                        ).model_dump(mode="json"),
                        make_normalized_ad(
                            f"{prefix}99", page_id=page_id, title="Unrequested Ad"
                        ).model_dump(mode="json"),
                    ],
                    cursor=None,
                )
            return gateway_response(
                [
                    make_normalized_ad(
                        f"{prefix}1", page_id=page_id, title="Sync Ad Page 1"
                    ).model_dump(mode="json")
                ],
                cursor="cursor-p1",
            )
        if req.url.path == "/api/v1/ads/page":
            return gateway_response(
                [
                    make_normalized_ad(
                        f"{prefix}3", page_id=page_id, title="Fanpage Ad"
                    ).model_dump(mode="json"),
                ],
                cursor=None,
            )
        raise AssertionError(f"Unexpected gateway path: {req.url.path}")

    gateway = GatewayClient(make_collector_settings(), httpx.MockTransport(handler))
    sync_service = AdsSynchronizationService(
        settings=make_collector_settings(
            ads_sync_enabled=True, ads_live_requests_enabled=True
        ),
        search_service=SearchService(gateway),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        session_factory=session_factory,
        clock=lambda: now,
    )
    access = make_granted_upstream_access()

    res1 = await sync_service.synchronize(
        SyncRequest(
            operation="sync_keyword",
            keyword="dep nam",
            idempotency_key=f"{idem_prefix}kw1",
            upstream_access=access,
        )
    )
    assert res1.status == "succeeded"
    assert res1.gateway_requests_made == 1
    assert res1.has_more is True
    assert res1.next_cursor == "cursor-p1"
    assert res1.counts.records_inserted == 1

    # Replaying exact succeeded key returns stored outcome with 0 Gateway calls.
    replay = await sync_service.synchronize(
        SyncRequest(
            operation="sync_keyword",
            keyword="dep nam",
            idempotency_key=f"{idem_prefix}kw1",
            upstream_access=access,
        )
    )
    assert replay.idempotent_replay is True
    assert replay.gateway_requests_made == 0
    assert len(calls) == 1

    # Explicit cursor continuation fetches page 2 only.
    res2 = await sync_service.synchronize(
        SyncRequest(
            operation="continue_cursor",
            keyword="dep nam",
            pagination_state=PaginationState(
                query_fingerprint=res1.query_fingerprint or ("a" * 64),
                next_cursor=res1.next_cursor,
            ),
            idempotency_key=f"{idem_prefix}kw2",
            upstream_access=access,
        )
    )
    assert res2.gateway_requests_made == 1
    assert res2.counts.records_inserted == 1
    assert res2.next_cursor is None

    # sync_fanpage collects from page ads endpoint.
    fanpage_res = await sync_service.synchronize(
        SyncRequest(
            operation="sync_fanpage",
            page_id=page_id,
            idempotency_key=f"{idem_prefix}fp1",
            upstream_access=access,
        )
    )
    assert fanpage_res.gateway_requests_made == 1
    assert fanpage_res.counts.records_inserted == 1

    # refresh_known persists ONLY the requested known_library_ids.
    refresh_res = await sync_service.synchronize(
        SyncRequest(
            operation="refresh_known",
            keyword="Fanpage Ad",
            page_id=page_id,
            known_library_ids=[f"{prefix}3"],
            idempotency_key=f"{idem_prefix}ref1",
            upstream_access=access,
        )
    )
    assert refresh_res.counts.records_received == 1
    assert refresh_res.counts.records_updated == 1

    async with session_factory() as session:
        stored_ids = set(
            (
                await session.scalars(
                    select(Advertisement.library_id).where(
                        Advertisement.library_id.like(f"{prefix}%")
                    )
                )
            ).all()
        )
    assert stored_ids == {f"{prefix}1", f"{prefix}2", f"{prefix}3"}


@pytest.mark.asyncio
async def test_atomic_claim_race_and_stale_lease_crash_recovery_postgres(pg_env):
    session_factory, tracker = pg_env
    prefix = f"t64life_{uuid4().hex[:8]}_"
    idem_prefix = f"idemlife_{uuid4().hex[:8]}_"
    tracker.lib_prefixes.append(prefix)
    tracker.idempotency_prefixes.append(idem_prefix)
    page_id = f"77{uuid4().int % 10**8:08d}"
    tracker.page_ids.append(page_id)

    now = datetime(2026, 12, 2, 14, 0, tzinfo=UTC)
    lifecycle = JobLifecycleService(session_factory=session_factory, clock=lambda: now)

    queued_desc, created = await lifecycle.enqueue_job(
        provider="toolzerhub",
        operation="sync_keyword",
        idempotency_key=f"{idem_prefix}race1",
        query_fingerprint="b" * 64,
        deadline_at=now + timedelta(minutes=5),
    )
    assert created is True
    assert queued_desc.status == "queued"

    # Two concurrent claims compete with FOR UPDATE SKIP LOCKED; strictly one wins.
    claim_a, claim_b = await asyncio.gather(
        lifecycle.claim_queued_job(worker_id="worker-a", lease_seconds=120),
        lifecycle.claim_queued_job(worker_id="worker-b", lease_seconds=120),
    )
    winners = [c for c in (claim_a, claim_b) if c is not None]
    assert len(winners) == 1
    winner = winners[0]
    loser_id = "worker-b" if winner.worker_id == "worker-a" else "worker-a"
    assert await lifecycle.renew_lease(winner.job_id, worker_id=winner.worker_id or "") is True
    assert await lifecycle.renew_lease(winner.job_id, worker_id=loser_id) is False

    # Worker executes claimed job end-to-end.
    calls: list[httpx.Request] = []
    gateway = GatewayClient(
        make_collector_settings(),
        httpx.MockTransport(
            lambda req: calls.append(req)
            or gateway_response(
                [make_normalized_ad(f"{prefix}claimed", page_id=page_id).model_dump(mode="json")]
            )
        ),
    )
    sync_service = AdsSynchronizationService(
        settings=make_collector_settings(
            ads_sync_enabled=True, ads_live_requests_enabled=True
        ),
        search_service=SearchService(gateway),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        session_factory=session_factory,
        clock=lambda: now,
    )
    worker = CollectorSyncWorker(
        synchronization_service=sync_service,
        lifecycle_service=lifecycle,
        settings=make_collector_settings(
            ads_sync_enabled=True, ads_live_requests_enabled=True
        ),
        worker_id=winner.worker_id or "worker-a",
        clock=lambda: now,
    )
    exec_result = await worker.execute_claimed_job(
        winner,
        SyncRequest(
            operation="sync_keyword",
            keyword="dep",
            upstream_access=make_granted_upstream_access(),
        ),
    )
    assert exec_result.job_id == winner.job_id
    assert exec_result.status == "succeeded"

    # Simulate crashed process holding expired lease + open IngestionBatch.
    stale_key = f"{idem_prefix}stale1"
    async with session_factory() as session:
        crashed_job, _ = await CollectorJobRepository(session).claim_or_get(
            provider="toolzerhub",
            operation="sync_keyword",
            idempotency_key=stale_key,
            query_fingerprint="c" * 64,
            started_at=now - timedelta(minutes=20),
            worker_id="crashed-worker",
            lease_expires_at=now - timedelta(minutes=5),
        )
        session.add(
            IngestionBatch(
                collector_job_id=crashed_job.id,
                provider="toolzerhub",
                operation="sync_keyword",
                query_fingerprint="c" * 64,
                status="running",
                started_at=now - timedelta(minutes=20),
                records_received=0,
                records_inserted=0,
                records_updated=0,
                records_skipped=0,
                idempotency_key=f"{stale_key}-batch0",
            )
        )
        tracker.job_ids.append(crashed_job.id)

    maint = MaintenanceWorker(
        lifecycle_service=lifecycle,
        retention_service=RetentionService(
            settings=make_collector_settings(),
            session_factory=session_factory,
            clock=lambda: now,
        ),
        settings=make_collector_settings(),
        clock=lambda: now,
    )
    maint_res = await maint.run_once(
        MaintenanceRunRequest(detect_stale_jobs=True, run_retention=False)
    )
    assert maint_res.interrupted_jobs is not None
    assert crashed_job.id in maint_res.interrupted_jobs.job_ids

    recovered = await lifecycle.get_job(crashed_job.id)
    assert recovered is not None
    assert recovered.status == "failed"
    assert recovered.error_code == "JOB_INTERRUPTED_STALE_LEASE"

    # Retrying stale interrupted key fails closed WITHOUT calling Gateway!
    before_calls = len(calls)
    with pytest.raises(DuplicateCollectorJobError):
        await sync_service.synchronize(
            SyncRequest(
                operation="sync_keyword",
                keyword="dep",
                idempotency_key=stale_key,
                upstream_access=make_granted_upstream_access(),
            )
        )
    assert len(calls) == before_calls


@pytest.mark.asyncio
async def test_retention_dry_run_deletion_and_mixed_source_quarantine_postgres(pg_env):
    session_factory, tracker = pg_env
    prefix = f"t64ret_{uuid4().hex[:8]}_"
    idem_prefix = f"idemret_{uuid4().hex[:8]}_"
    tracker.lib_prefixes.append(prefix)
    tracker.idempotency_prefixes.append(idem_prefix)

    p_valid = f"61{uuid4().hex[:8]}"
    p_expired = f"62{uuid4().hex[:8]}"
    p_revoked = f"63{uuid4().hex[:8]}"
    p_mixed = f"64{uuid4().hex[:8]}"
    tracker.page_ids.extend([p_valid, p_expired, p_revoked, p_mixed])

    now = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
    old_job_time = now - timedelta(hours=120)

    async with session_factory() as session:
        await _seed_ad(
            session,
            library_id=f"{prefix}valid",
            page_id=p_valid,
            title="Valid Protected Ad",
            status="active",
            start_date=now.date(),
            first_seen_at=now - timedelta(days=1),
            last_seen_at=now,
            country_code="TH",
        )
        await _seed_ad(
            session,
            library_id=f"{prefix}expired",
            page_id=p_expired,
            title="Expired Single Ad",
            status="inactive",
            start_date=now.date() - timedelta(days=10),
            first_seen_at=now - timedelta(days=10),
            last_seen_at=now - timedelta(days=5),
            country_code="TH",
            retention_expires_at=now - timedelta(hours=1),
        )
        await _seed_ad(
            session,
            library_id=f"{prefix}revoked",
            page_id=p_revoked,
            title="Revoked Provider Ad",
            status="active",
            start_date=now.date(),
            first_seen_at=now - timedelta(days=2),
            last_seen_at=now,
            country_code="TH",
            provider="revoked_vendor",
        )
        mixed = await _seed_ad(
            session,
            library_id=f"{prefix}mixed",
            page_id=p_mixed,
            title="Mixed Provenance Ad",
            status="active",
            start_date=now.date(),
            first_seen_at=now - timedelta(days=2),
            last_seen_at=now,
            country_code="TH",
            provider="toolzerhub",
        )
        mixed.sources.append(
            AdvertisementSource(
                provider="bad_vendor",
                provider_record_id=f"{prefix}mixed_bad",
                operation="seed",
                retention_policy="until_expiry",
                retention_expires_at=now - timedelta(minutes=10),
                permission_status="mock_verified",
                permission_metadata={"scope": "stale-secret-scope"},
                first_seen_at=now - timedelta(days=2),
                last_seen_at=now - timedelta(days=1),
            )
        )
        mixed.creatives.append(
            Creative(
                source_provider="bad_vendor",
                provider_creative_id="bad-creative-1",
                media_type="image",
                media_url_kind="public",
                media_url="https://cdn.example/public/bad.jpg",
                first_seen_at=now - timedelta(days=2),
                last_seen_at=now - timedelta(days=1),
            )
        )
        await session.flush()
        session.add(
            AdvertisementObservation(
                advertisement_id=mixed.id,
                provider="bad_vendor",
                observed_at=now - timedelta(days=1),
                status="active",
                observation_fingerprint=hashlib.sha256(
                    f"{prefix}mixed_obs".encode()
                ).hexdigest(),
            )
        )
        old_job, _ = await CollectorJobRepository(session).claim_or_get(
            provider="toolzerhub",
            operation="sync_keyword",
            idempotency_key=f"{idem_prefix}old_done",
            query_fingerprint="d" * 64,
            started_at=old_job_time,
        )
        await CollectorJobRepository(session).finalize(
            old_job.id,
            status="succeeded",
            completed_at=old_job_time + timedelta(minutes=1),
            records_received=0,
            records_inserted=0,
            records_updated=0,
            records_skipped=0,
        )

    retention = RetentionService(
        settings=make_collector_settings(
            ads_retention_cleanup_enabled=True,
            ads_retention_batch_size=100,
            job_retention_hours=72,
        ),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        session_factory=session_factory,
        clock=lambda: now,
    )

    dry_report = await retention.run_cleanup(
        RetentionCleanupRequest(
            dry_run=True,
            revoked_providers=frozenset({"revoked_vendor"}),
        )
    )
    assert dry_report.dry_run is True
    assert dry_report.ads_deleted >= 2
    assert dry_report.mixed_source_ads_quarantined >= 1
    assert dry_report.jobs_deleted >= 1

    # Dry run must leave rows intact.
    async with session_factory() as session:
        still_present = (
            await session.scalars(
                select(Advertisement.library_id).where(
                    Advertisement.library_id.like(f"{prefix}%")
                )
            )
        ).all()
        assert len(still_present) == 4

    exec_report = await retention.run_cleanup(
        RetentionCleanupRequest(
            dry_run=False,
            revoked_providers=frozenset({"revoked_vendor"}),
        )
    )
    assert exec_report.dry_run is False
    assert exec_report.ads_deleted >= 2
    assert exec_report.mixed_source_ads_quarantined >= 1
    assert exec_report.creatives_deleted >= 1
    assert exec_report.observations_deleted >= 1
    assert exec_report.fanpages_deleted >= 2
    assert exec_report.jobs_deleted >= 1

    async with session_factory() as session:
        remaining = set(
            (
                await session.scalars(
                    select(Advertisement.library_id).where(
                        Advertisement.library_id.like(f"{prefix}%")
                    )
                )
            ).all()
        )
        assert remaining == {f"{prefix}valid", f"{prefix}mixed"}

        bad_sources = (
            await session.scalars(
                select(AdvertisementSource).where(
                    AdvertisementSource.provider_record_id == f"{prefix}mixed_bad"
                )
            )
        ).all()
        assert len(bad_sources) == 1
        assert bad_sources[0].permission_status == "expired"
        assert bad_sources[0].permission_metadata is None

    # Mixed ad remains fail-closed excluded from library search!
    library = AdsLibraryService(
        local_search_service=LocalSearchService(
            settings=make_local_search_settings(),
            policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
            session_factory=session_factory,
            clock=lambda: now,
        ),
        clock=lambda: now,
    )
    visible = await library.browse(
        LibraryQuery(
            tab="all", filters=LocalSearchFilters(country="TH"), page_size=10
        )
    )
    assert [ad.library_id for ad in visible.items] == [f"{prefix}valid"]


@pytest.mark.asyncio
async def test_collector_worker_timeout_cancels_and_finalizes_postgres(pg_env):
    session_factory, tracker = pg_env
    idem_prefix = f"idemto_{uuid4().hex[:8]}_"
    tracker.idempotency_prefixes.append(idem_prefix)
    now = datetime(2026, 12, 2, 16, 0, tzinfo=UTC)

    request_started = asyncio.Event()

    class _SlowTransport(httpx.MockTransport):
        def __init__(self) -> None:
            super().__init__(lambda _req: gateway_response([]))

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            request_started.set()
            await asyncio.Event().wait()
            return gateway_response([])

    gateway = GatewayClient(make_collector_settings(), _SlowTransport())
    sync_service = AdsSynchronizationService(
        settings=make_collector_settings(
            ads_sync_enabled=True, ads_live_requests_enabled=True
        ),
        search_service=SearchService(gateway),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub")),
        session_factory=session_factory,
        clock=lambda: now,
    )
    worker = CollectorSyncWorker(
        synchronization_service=sync_service,
        lifecycle_service=JobLifecycleService(session_factory=session_factory),
        settings=make_collector_settings(
            ads_sync_enabled=True, ads_live_requests_enabled=True
        ),
        clock=lambda: now,
    )

    with pytest.raises(CollectorTimeoutError):
        await worker.run_sync(
            SyncRequest(
                operation="sync_keyword",
                keyword="slow query",
                idempotency_key=f"{idem_prefix}timeout1",
                upstream_access=make_granted_upstream_access(),
            ),
            # Allow the real PostgreSQL job claim to commit before testing HTTP cancellation.
            timeout_seconds=3.0,
        )

    assert request_started.is_set()
    lifecycle = JobLifecycleService(session_factory=session_factory)
    desc = await lifecycle.get_by_idempotency_key(f"{idem_prefix}timeout1")
    assert desc is not None
    assert desc.status in {"failed", "cancelled"}
