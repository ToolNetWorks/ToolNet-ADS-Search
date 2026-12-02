from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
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
from backend.app.models.domain import advertisement_domains
from backend.app.providers.gateway import GatewayClient
from backend.app.repositories.ingestion import IngestionBatchRepository
from backend.app.schemas.search import SearchQuery
from backend.app.services.collector import (
    BatchIngestionCoordinator,
    CollectionRequest,
    CollectorError,
    CollectorService,
    DuplicateCollectorJobError,
    IngestAdsRequest,
    InvalidAdvertisementError,
)
from backend.app.services.search import SearchService
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.gateway import gateway_response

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


def _assert_loopback(address) -> None:
    if not isinstance(address, tuple) or not address:
        raise AssertionError("Integration tests may access loopback PostgreSQL only.")
    try:
        ip = ipaddress.ip_address(address[0])
    except ValueError:
        raise AssertionError("Integration tests may not perform DNS lookups.") from None
    if not ip.is_loopback:
        raise AssertionError("Integration tests may access loopback PostgreSQL only.")


@pytest.fixture
def allow_loopback_pg(monkeypatch):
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


class _TestCleanupRegistry:
    def __init__(self) -> None:
        self.job_ids: list[UUID] = []
        self.ad_keys: list[tuple[str, str]] = []
        self.page_keys: list[tuple[str, str]] = []
        self.hostnames: list[str] = []


@pytest_asyncio.fixture
async def pg_ctx(allow_loopback_pg):
    url = _validate_local_test_url()
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"command_timeout": 15, "statement_cache_size": 0},
    )
    session_maker = async_sessionmaker(
        engine, expire_on_commit=False, autoflush=False
    )
    registry = _TestCleanupRegistry()

    try:
        yield engine, session_maker, registry
    finally:
        async with session_maker.begin() as cleanup:
            if registry.ad_keys:
                lib_ids = [lid for _, lid in registry.ad_keys]
                await cleanup.execute(
                    delete(Advertisement).where(Advertisement.library_id.in_(lib_ids))
                )
            if registry.page_keys:
                page_ids = [pid for _, pid in registry.page_keys]
                await cleanup.execute(
                    delete(Fanpage).where(Fanpage.page_id.in_(page_ids))
                )
            if registry.hostnames:
                await cleanup.execute(
                    delete(Domain).where(Domain.hostname.in_(registry.hostnames))
                )
            if registry.job_ids:
                await cleanup.execute(
                    delete(CollectorJob).where(CollectorJob.id.in_(registry.job_ids))
                )
        await engine.dispose()


def _service_for(
    session_maker: async_sessionmaker[AsyncSession],
    *,
    providers: tuple[str, ...] = ("toolzerhub", "rapidapi"),
    gateway_handler=None,
    coordinator: BatchIngestionCoordinator | None = None,
) -> CollectorService:
    policies = make_policy_registry(
        *(make_storable_policy(provider) for provider in providers)
    )
    search_service = None
    if gateway_handler is not None:
        search_service = SearchService(
            GatewayClient(
                make_collector_settings(),
                httpx.MockTransport(gateway_handler),
            )
        )
    return CollectorService(
        settings=make_collector_settings(),
        search_service=search_service,
        policy_registry=policies,
        session_factory=session_maker.begin,
        coordinator=coordinator,
    )


@pytest.mark.asyncio
async def test_ingest_new_update_older_snapshot_null_protection_and_multi_provider(
    pg_ctx,
):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    lib_id = f"lib-{suffix}"
    page_id = f"page-{suffix}"
    host = f"shop-{suffix}.brand.com.vn"
    reg.ad_keys.append(("meta", lib_id))
    reg.page_keys.append(("meta", page_id))
    reg.hostnames.append(host)

    service = _service_for(session_maker)
    t1 = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 2, 11, 0, tzinfo=UTC)
    t0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)

    # 1. Insert new ad from provider A at t1.
    r1 = await service.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib_id,
                    provider="toolzerhub",
                    page_id=page_id,
                    page_name="Brand Official",
                    title="Original Title",
                    body="Original Body",
                    landing_url=f"https://{host}/item?token=secret",
                    is_active=True,
                    impressions={"lower": 100, "upper": 200},
                )
            ],
            provider="toolzerhub",
            country_code="VN",
            cache_state="miss",
            response_received_at=t1,
        )
    )
    reg.job_ids.append(r1.job_id)
    assert r1.status == "succeeded"
    assert r1.counts.records_inserted == 1
    assert r1.counts.fanpages_upserted == 1
    assert r1.counts.creatives_upserted == 1
    assert r1.counts.domains_upserted == 1
    assert r1.counts.verified_domain_links == 0  # Unverified domains not linked!
    assert r1.counts.observations_inserted == 1

    # 2. Newer snapshot at t2 from provider B (null title must NOT overwrite valid title).
    r2 = await service.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib_id,
                    provider="rapidapi",
                    page_id=page_id,
                    page_name=None,
                    title=None,
                    body="Updated Body",
                    landing_url=f"https://{host}/item2",
                    is_active=False,
                    impressions={"lower": 300, "upper": 500},
                )
            ],
            provider="rapidapi",
            country_code="VN",
            cache_state="miss",
            response_received_at=t2,
        )
    )
    reg.job_ids.append(r2.job_id)
    assert r2.counts.records_updated == 1

    # 3. Older snapshot at t0 must NOT overwrite newer data or move last_seen_at backward.
    r3 = await service.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib_id,
                    provider="toolzerhub",
                    page_id=page_id,
                    page_name="Stale Name",
                    title="Stale Old Title",
                    body="Stale Old Body",
                    is_active=True,
                    impressions={"lower": 10, "upper": 20},
                )
            ],
            provider="toolzerhub",
            country_code="VN",
            cache_state="miss",
            response_received_at=t0,
        )
    )
    reg.job_ids.append(r3.job_id)
    assert r3.counts.records_skipped == 1

    async with session_maker() as session:
        ads = (
            await session.scalars(
                select(Advertisement).where(Advertisement.library_id == lib_id)
            )
        ).all()
        assert len(ads) == 1
        ad = ads[0]
        assert ad.title == "Original Title"
        assert ad.body == "Updated Body"
        assert ad.status == "inactive"
        assert ad.impressions_min == 300
        assert ad.impressions_max == 500
        assert ad.first_seen_at == t1
        assert ad.last_seen_at == t2

        fanpage = await session.scalar(
            select(Fanpage).where(Fanpage.page_id == page_id)
        )
        assert fanpage is not None
        assert fanpage.page_name == "Brand Official"
        assert fanpage.followers is None and fanpage.likes is None

        sources = (
            await session.scalars(
                select(AdvertisementSource).where(
                    AdvertisementSource.advertisement_id == ad.id
                )
            )
        ).all()
        assert {s.provider for s in sources} == {"toolzerhub", "rapidapi"}

        obs = (
            await session.scalars(
                select(AdvertisementObservation).where(
                    AdvertisementObservation.advertisement_id == ad.id
                )
            )
        ).all()
        assert len(obs) == 3

        domain = await session.scalar(select(Domain).where(Domain.hostname == host))
        assert domain is not None
        assert domain.registrable_domain == "brand.com.vn"
        assert domain.verification_status == "unverified"
        links = (
            await session.execute(
                select(advertisement_domains).where(
                    advertisement_domains.c.advertisement_id == ad.id
                )
            )
        ).all()
        assert links == []


@pytest.mark.asyncio
async def test_cache_hit_and_stale_do_not_advance_last_seen_or_fabricate_scans(pg_ctx):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    lib_id = f"lib-cache-{suffix}"
    page_id = f"page-cache-{suffix}"
    reg.ad_keys.append(("meta", lib_id))
    reg.page_keys.append(("meta", page_id))

    service = _service_for(session_maker)
    t_real = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    t_cache_1 = datetime(2026, 12, 2, 10, 30, tzinfo=UTC)
    t_cache_2 = datetime(2026, 12, 2, 11, 0, tzinfo=UTC)

    r1 = await service.ingest_ads(
        IngestAdsRequest(
            ads=[make_normalized_ad(lib_id, page_id=page_id, landing_url=None)],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=t_real,
        )
    )
    reg.job_ids.append(r1.job_id)

    # Read cache hit twice without source timestamp: neither bumps last_seen_at nor duplicates obs.
    r2 = await service.ingest_ads(
        IngestAdsRequest(
            ads=[make_normalized_ad(lib_id, page_id=page_id, landing_url=None)],
            provider="toolzerhub",
            cache_state="hit",
            response_received_at=t_cache_1,
        )
    )
    reg.job_ids.append(r2.job_id)
    r3 = await service.ingest_ads(
        IngestAdsRequest(
            ads=[make_normalized_ad(lib_id, page_id=page_id, landing_url=None)],
            provider="toolzerhub",
            cache_state="hit",
            response_received_at=t_cache_2,
        )
    )
    reg.job_ids.append(r3.job_id)

    assert r2.counts.observations_inserted == 1
    assert r3.counts.observations_inserted == 0
    assert r2.counts.records_skipped == 1
    assert r3.counts.records_skipped == 1

    async with session_maker() as session:
        ad = await session.scalar(
            select(Advertisement).where(Advertisement.library_id == lib_id)
        )
        assert ad is not None
        assert ad.last_seen_at == t_real
        assert ad.status == "active"


@pytest.mark.asyncio
async def test_verified_domain_links_and_distinct_ads_with_same_creative_stay_separate(
    pg_ctx,
):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    host = f"verified-{suffix}.example.com"
    lib_a = f"lib-a-{suffix}"
    lib_b = f"lib-b-{suffix}"
    reg.hostnames.append(host)
    reg.ad_keys.extend([("meta", lib_a), ("meta", lib_b)])

    async with session_maker.begin() as session:
        session.add(
            Domain(
                hostname=host,
                registrable_domain="example.com",
                verification_status="verified",
                verification_provider="offline-verifier",
                verification_reference="verify-ref-1",
                first_seen_at=datetime(2026, 12, 1, tzinfo=UTC),
                last_seen_at=datetime(2026, 12, 1, tzinfo=UTC),
            )
        )

    service = _service_for(session_maker)
    shared_media = [
        {
            "type": "image",
            "url": "https://cdn.example/shared.jpg",
            "sha256": "a" * 64,
        }
    ]
    res = await service.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib_a,
                    page_id=None,
                    landing_url=f"https://{host}/p1",
                    media=shared_media,
                ),
                make_normalized_ad(
                    lib_b,
                    page_id=None,
                    landing_url=f"https://{host}/p2",
                    media=shared_media,
                ),
            ],
            provider="toolzerhub",
            cache_state="miss",
        )
    )
    reg.job_ids.append(res.job_id)
    assert res.counts.records_inserted == 2
    assert res.counts.verified_domain_links == 2
    assert res.counts.creatives_upserted == 2

    async with session_maker() as session:
        ads = (
            await session.scalars(
                select(Advertisement).where(
                    Advertisement.library_id.in_([lib_a, lib_b])
                )
            )
        ).all()
        assert len(ads) == 2
        creatives = (
            await session.scalars(
                select(Creative).where(
                    Creative.advertisement_id.in_([ad.id for ad in ads])
                )
            )
        ).all()
        assert len(creatives) == 2


@pytest.mark.asyncio
async def test_concurrent_jobs_same_key_and_overlapping_ads(pg_ctx):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    shared_key = f"concurrent-key-{suffix}"
    overlap_lib = f"overlap-{suffix}"
    reg.ad_keys.append(("meta", overlap_lib))

    # 1. Two concurrent jobs with the exact same idempotency_key: only one runs.
    gate = asyncio.Event()
    calls = 0

    def slow_handler(request):
        nonlocal calls
        calls += 1
        return gateway_response(
            [make_normalized_ad(overlap_lib, page_id=None, landing_url=None).model_dump()]
        )

    service = _service_for(session_maker, gateway_handler=slow_handler)
    original_search = service.search_service.search  # type: ignore[union-attr]

    async def gated_search(query):
        gate.set()
        await asyncio.sleep(0.05)
        return await original_search(query)

    service.search_service.search = gated_search  # type: ignore[union-attr,method-assign]

    req = CollectionRequest(
        query=SearchQuery(keyword="dep"),
        idempotency_key=shared_key,
    )
    # Use two separate CollectorService instances so local semaphore doesn't serialize them.
    service_2 = _service_for(session_maker, gateway_handler=slow_handler)
    service_2.search_service.search = gated_search  # type: ignore[union-attr,method-assign]

    outcomes = await asyncio.gather(
        service.collect_query(req),
        service_2.collect_query(req),
        return_exceptions=True,
    )
    successes = [o for o in outcomes if not isinstance(o, BaseException)]
    failures = [o for o in outcomes if isinstance(o, DuplicateCollectorJobError)]
    assert len(successes) == 1
    assert len(failures) == 1
    reg.job_ids.append(successes[0].job_id)

    # 2. Two concurrent jobs with DIFFERENT idempotency keys ingesting overlapping ad:
    service_a = _service_for(session_maker)
    service_b = _service_for(session_maker)
    ad_payload_a = make_normalized_ad(
        overlap_lib,
        provider="toolzerhub",
        page_id=None,
        landing_url=None,
        title="Concurrent Title",
    )
    ad_payload_b = make_normalized_ad(
        overlap_lib,
        provider="rapidapi",
        page_id=None,
        landing_url=None,
        title="Concurrent Title",
    )
    res_a, res_b = await asyncio.gather(
        service_a.ingest_ads(
            IngestAdsRequest(
                ads=[ad_payload_a],
                provider="toolzerhub",
                idempotency_key=f"conc-a-{suffix}",
            )
        ),
        service_b.ingest_ads(
            IngestAdsRequest(
                ads=[ad_payload_b],
                provider="rapidapi",
                idempotency_key=f"conc-b-{suffix}",
            )
        ),
    )
    reg.job_ids.extend([res_a.job_id, res_b.job_id])

    async with session_maker() as session:
        rows = (
            await session.scalars(
                select(Advertisement).where(Advertisement.library_id == overlap_lib)
            )
        ).all()
        assert len(rows) == 1


@pytest.mark.asyncio
async def test_idempotent_job_and_batch_prevent_duplicate_writes(pg_ctx):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    job_key = f"idem-job-{suffix}"
    lib_id = f"lib-idem-{suffix}"
    reg.ad_keys.append(("meta", lib_id))

    gateway_calls = 0

    def handler(request):
        nonlocal gateway_calls
        gateway_calls += 1
        return gateway_response(
            [make_normalized_ad(lib_id, page_id=None, landing_url=None).model_dump()]
        )

    service = _service_for(session_maker, gateway_handler=handler)
    req = CollectionRequest(query=SearchQuery(keyword="dep"), idempotency_key=job_key)
    first = await service.collect_query(req)
    reg.job_ids.append(first.job_id)
    second = await service.collect_query(req)

    assert gateway_calls == 1
    assert first.idempotent_replay is False
    assert second.idempotent_replay is True
    assert second.gateway_requests_made == 0
    assert second.job_id == first.job_id

    # Idempotent batch replay directly under an existing job:
    coordinator = BatchIngestionCoordinator()
    policy = make_storable_policy("toolzerhub")
    now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    batch_ad = make_normalized_ad(lib_id, page_id=None, landing_url=None)
    async with session_maker.begin() as session:
        first_batch = await coordinator.ingest_batch(
            session,
            job_id=first.job_id,
            raw_records=[batch_ad],
            provider="toolzerhub",
            platform="meta",
            operation="search",
            policy=policy,
            query_fingerprint=first.query_fingerprint,
            default_country_code="VN",
            cache_state="miss",
            response_received_at=now,
            source_observed_at=None,
            batch_index=1,
        )
        assert first_batch.idempotent_replay is False

        replay_batch = await coordinator.ingest_batch(
            session,
            job_id=first.job_id,
            raw_records=[batch_ad],
            provider="toolzerhub",
            platform="meta",
            operation="search",
            policy=policy,
            query_fingerprint=first.query_fingerprint,
            default_country_code="VN",
            cache_state="miss",
            response_received_at=now,
            source_observed_at=None,
            batch_index=1,
        )
        assert replay_batch.idempotent_replay is True
        assert replay_batch.batch_id == first_batch.batch_id
        batches = (
            await session.scalars(
                select(IngestionBatch).where(
                    IngestionBatch.collector_job_id == first.job_id
                )
            )
        ).all()
        assert len(batches) == 2
        assert await IngestionBatchRepository(session).get_by_job_and_idempotency_key(
            first.job_id, batches[0].idempotency_key
        )


@pytest.mark.asyncio
async def test_partial_batch_all_invalid_and_transaction_rollback(pg_ctx):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    valid_lib = f"lib-part-{suffix}"
    reg.ad_keys.append(("meta", valid_lib))

    service = _service_for(session_maker)
    partial_res = await service.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(valid_lib, page_id=None, landing_url=None),
                {"provider": "toolzerhub", "library_id": "bad", "start_date": "2026-12-10", "end_date": "2026-12-01"},
                make_normalized_ad(valid_lib, page_id=None, landing_url=None),
            ],
            provider="toolzerhub",
            idempotency_key=f"partial-{suffix}",
        )
    )
    reg.job_ids.append(partial_res.job_id)
    assert partial_res.status == "partial"
    assert partial_res.counts.records_received == 3
    assert partial_res.counts.records_inserted == 1
    assert partial_res.counts.records_skipped == 2
    assert partial_res.counts.records_failed == 1
    assert [s.reason for s in partial_res.skipped_records] == [
        "invalid_date_range",
        "duplicate_in_batch",
    ]

    with pytest.raises(InvalidAdvertisementError):
        await service.ingest_ads(
            IngestAdsRequest(
                ads=[{"provider": "toolzerhub", "library_id": ""}],
                provider="toolzerhub",
                idempotency_key=f"all-invalid-{suffix}",
            )
        )
    async with session_maker() as session:
        failed_job = await session.scalar(
            select(CollectorJob).where(
                CollectorJob.idempotency_key == f"all-invalid-{suffix}"
            )
        )
        assert failed_job is not None
        reg.job_ids.append(failed_job.id)
        assert failed_job.status == "failed"
        assert failed_job.error_code == InvalidAdvertisementError.code

    # Transaction rollback: fault after ad write must roll back the entire batch.
    rollback_lib = f"lib-rb-{suffix}"
    reg.ad_keys.append(("meta", rollback_lib))

    class FailingObservationCoordinator(BatchIngestionCoordinator):
        async def _write_prepared_batch(self, session, **kwargs):
            await super()._write_prepared_batch(session, **kwargs)
            raise RuntimeError("controlled batch rollback")

    rb_service = _service_for(
        session_maker, coordinator=FailingObservationCoordinator()
    )
    with pytest.raises(CollectorError):
        await rb_service.ingest_ads(
            IngestAdsRequest(
                ads=[make_normalized_ad(rollback_lib, page_id=None, landing_url=None)],
                provider="toolzerhub",
                idempotency_key=f"rb-job-{suffix}",
            )
        )
    async with session_maker() as session:
        assert (
            await session.scalar(
                select(Advertisement).where(Advertisement.library_id == rollback_lib)
            )
            is None
        )
        rb_job = await session.scalar(
            select(CollectorJob).where(
                CollectorJob.idempotency_key == f"rb-job-{suffix}"
            )
        )
        assert rb_job is not None
        reg.job_ids.append(rb_job.id)
        assert rb_job.status == "failed"


@pytest.mark.asyncio
async def test_batch_ingestion_has_constant_o1_query_count_no_n_plus_1(pg_ctx):
    engine: AsyncEngine
    engine, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:8]
    service = _service_for(session_maker)

    async def measure_batch(size: int, tag: str) -> int:
        ads = []
        for idx in range(size):
            lib_id = f"bench-{tag}-{suffix}-{idx}"
            page_id = f"bench-page-{tag}-{suffix}-{idx}"
            host = f"shop-{tag}-{idx}-{suffix}.example.com"
            reg.ad_keys.append(("meta", lib_id))
            reg.page_keys.append(("meta", page_id))
            reg.hostnames.append(host)
            ads.append(
                make_normalized_ad(
                    lib_id,
                    page_id=page_id,
                    page_name=f"Page {idx}",
                    landing_url=f"https://{host}/p/{idx}",
                )
            )

        queries = 0

        def count_sql(conn, cursor, statement, parameters, context, executemany):
            nonlocal queries
            queries += 1

        event.listen(engine.sync_engine, "before_cursor_execute", count_sql)
        try:
            res = await service.ingest_ads(
                IngestAdsRequest(
                    ads=ads,
                    provider="toolzerhub",
                    idempotency_key=f"bench-{tag}-{suffix}",
                )
            )
            reg.job_ids.append(res.job_id)
            assert res.counts.records_inserted == size
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count_sql)
        return queries

    q_5 = await measure_batch(5, "5")
    q_25 = await measure_batch(25, "25")

    # Query count is strictly O(1) (~11 statements across claim + batch), not proportional to N.
    assert q_5 == q_25
    assert q_25 <= 15
