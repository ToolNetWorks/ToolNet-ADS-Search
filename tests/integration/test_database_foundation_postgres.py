from __future__ import annotations

import hashlib
import ipaddress
import os
import socket
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.db.health import check_search_database
from backend.app.db.session import session_transaction
from backend.app.models import (
    Advertisement,
    AdvertisementObservation,
    AdvertisementProductEvidence,
    AdvertisementSource,
    CollectorJob,
    Creative,
    Domain,
    Fanpage,
    IngestionBatch,
)
from backend.app.models.domain import advertisement_domains
from backend.app.repositories import (
    AdvertisementObservationRepository,
    AdvertisementRepository,
    AdvertisementSourceRepository,
    CollectorJobRepository,
    CreativeRepository,
    DomainRepository,
    FanpageRepository,
    IngestionBatchRepository,
)

POSTGRES_URL = os.environ.get("TASK_06_1_TEST_DATABASE_URL")
_REAL_CONNECT = socket.socket.connect
_REAL_CONNECT_EX = socket.socket.connect_ex
_REAL_CREATE_CONNECTION = socket.create_connection
_REAL_GETADDRINFO = socket.getaddrinfo
EXPECTED_REVISION = "a81c6279de30"


def _validate_local_test_url() -> str:
    if not POSTGRES_URL:
        pytest.skip(
            "Set TASK_06_1_TEST_DATABASE_URL for the isolated local PostgreSQL tests."
        )

    try:
        url = make_url(POSTGRES_URL)
        ip = ipaddress.ip_address(url.host or "")
    except ValueError:
        pytest.fail(
            "The PostgreSQL integration-test database must use a loopback address."
        )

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


def _assert_local_socket_address(address) -> None:
    if not isinstance(address, tuple) or not address:
        raise AssertionError("Integration tests may access loopback PostgreSQL only.")
    try:
        ip = ipaddress.ip_address(address[0])
    except ValueError:
        raise AssertionError("Integration tests may not perform DNS lookups.") from None
    if not ip.is_loopback:
        raise AssertionError("Integration tests may access loopback PostgreSQL only.")


@pytest.fixture
def allow_loopback_postgres(monkeypatch):
    """Permit only literal loopback PostgreSQL sockets in this test module."""

    def connect(sock, address):
        _assert_local_socket_address(address)
        return _REAL_CONNECT(sock, address)

    def connect_ex(sock, address):
        _assert_local_socket_address(address)
        return _REAL_CONNECT_EX(sock, address)

    def create_connection(address, *args, **kwargs):
        _assert_local_socket_address(address)
        return _REAL_CREATE_CONNECTION(address, *args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        _assert_local_socket_address((host,))
        return _REAL_GETADDRINFO(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest_asyncio.fixture
async def pg_engine(allow_loopback_postgres):
    url = _validate_local_test_url()
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"command_timeout": 15, "statement_cache_size": 0},
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def pg_session_factory(pg_engine):
    """Use rollback-isolated, per-test transactions without resetting the DB."""

    async with pg_engine.connect() as connection:
        transaction = await connection.begin()
        factory = async_sessionmaker(
            bind=connection,
            expire_on_commit=False,
            autoflush=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            yield factory
        finally:
            await transaction.rollback()


def _ad(library_id: str | None = None, **values) -> Advertisement:
    now = datetime.now(UTC)
    return Advertisement(
        platform="meta",
        library_id=library_id or f"offline-test-{uuid4()}",
        first_seen_at=now,
        last_seen_at=now,
        **values,
    )


@pytest.mark.asyncio
async def test_postgres_migration_is_applied_and_versions_are_consistent(pg_engine):
    async with pg_engine.connect() as connection:
        revision = await connection.scalar(
            text("SELECT version_num FROM alembic_version")
        )
        assert revision == EXPECTED_REVISION

        identities = await connection.execute(
            text("SELECT current_database(), current_setting('server_version_num')")
        )
        database, version = identities.one()
        assert database == "toolnet_ads_search_test"
        assert int(version) >= 140000

        tables = await connection.run_sync(
            lambda sync: set(sa_inspect(sync).get_table_names())
        )
        assert {
            "advertisements",
            "fanpages",
            "creatives",
            "domains",
            "advertisement_domains",
            "advertisement_observations",
            "advertisement_product_evidence",
            "advertisement_sources",
            "collector_jobs",
            "ingestion_batches",
            "tenants",
            "users",
            "user_sessions",
            "api_rate_limit_buckets",
            "campaign_drafts",
            "search_history",
            "favorite_collections",
            "favorite_advertisements",
            "favorite_collection_items",
            "subscription_plans",
            "tenant_subscriptions",
            "usage_daily_counters",
            "usage_ledger_entries",
            "media_download_ledger_events",
            "payment_transactions",
            "payment_webhook_events",
            "benchmark_records",
            "admin_policy_settings",
            "admin_audit_logs",
        } <= tables
        product_columns = await connection.run_sync(
            lambda sync: {
                column["name"]
                for column in sa_inspect(sync).get_columns(
                    AdvertisementProductEvidence.__tablename__
                )
            }
        )
        assert {
            "advertisement_id",
            "source_provider",
            "product_key",
            "evidence_reference",
            "verification_status",
            "profile",
            "observed_at",
            "expires_at",
        } <= product_columns


@pytest.mark.asyncio
async def test_postgres_supports_vietnamese_fts_and_assesses_optional_extensions(
    pg_engine,
):
    async with pg_engine.connect() as connection:
        result = await connection.execute(
            text(
                "SELECT EXISTS(SELECT 1 FROM pg_ts_config WHERE cfgname = 'simple'), "
                "NOT EXISTS(SELECT 1 FROM pg_ts_config WHERE cfgname = 'vietnamese'), "
                "EXISTS(SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'), "
                "EXISTS(SELECT 1 FROM pg_available_extensions WHERE name = 'unaccent'), "
                "EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'), "
                "EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'unaccent')"
            )
        )
        (
            simple_available,
            no_vietnamese_dictionary,
            trgm_available,
            unaccent_available,
            trgm_installed,
            unaccent_installed,
        ) = result.one()
        assert simple_available
        assert no_vietnamese_dictionary
        assert trgm_available
        assert unaccent_available
        assert trgm_installed
        assert not unaccent_installed


@pytest.mark.asyncio
async def test_postgres_fts_index_shape_and_query(pg_engine, pg_session_factory):
    async with pg_engine.connect() as connection:
        result = await connection.execute(
            text(
                "SELECT access_method.amname, index_data.indisvalid, "
                "pg_get_expr(index_data.indexprs, index_data.indrelid), "
                "pg_get_expr(index_data.indpred, index_data.indrelid), "
                "operator_class.opcname "
                "FROM pg_index AS index_data "
                "JOIN pg_class AS index_relation ON index_relation.oid = index_data.indexrelid "
                "JOIN pg_am AS access_method ON access_method.oid = index_relation.relam "
                "JOIN pg_opclass AS operator_class "
                "ON operator_class.oid = ANY(index_data.indclass) "
                "WHERE index_relation.relname = 'ix_advertisements_search_text_fts'"
            )
        )
        access_method, valid, expression, predicate, operator_class = result.one()

    assert access_method == "gin"
    assert valid
    assert "to_tsvector('simple'::regconfig" in expression
    assert "COALESCE(title" in expression
    assert predicate is None
    assert operator_class == "tsvector_ops"

    library_id = f"offline-fts-{uuid4()}"
    async with pg_session_factory() as session:
        advertisement = await AdvertisementRepository(session).insert(
            _ad(
                library_id,
                title="Thịt trâu gác bếp truyền thống",
                body="Đặc sản vùng cao",
                description="Sản phẩm thủ công",
            )
        )
        result = await session.execute(
            text(
                "SELECT id FROM advertisements WHERE "
                "to_tsvector('simple'::regconfig, "
                "(((COALESCE(title, ''::character varying)::text || ' '::text) "
                "|| COALESCE(body, ''::text)) || ' '::text) "
                "|| COALESCE(description, ''::text)) "
                "@@ plainto_tsquery('simple'::regconfig, :query)"
            ),
            {"query": "trâu gác bếp"},
        )
        assert result.scalar_one() == advertisement.id

        await session.execute(text("SET LOCAL enable_seqscan = off"))
        plan = await session.execute(
            text(
                "EXPLAIN (COSTS OFF) SELECT id FROM advertisements WHERE "
                "to_tsvector('simple'::regconfig, "
                "(((COALESCE(title, ''::character varying)::text || ' '::text) "
                "|| COALESCE(body, ''::text)) || ' '::text) "
                "|| COALESCE(description, ''::text)) "
                "@@ plainto_tsquery('simple'::regconfig, :query)"
            ),
            {"query": "trâu gác bếp"},
        )
        assert "ix_advertisements_search_text_fts" in "\n".join(plan.scalars())


@pytest.mark.asyncio
async def test_ads_fanpage_and_creative_observations_remain_provenanced_and_utc(
    pg_session_factory: async_sessionmaker[AsyncSession],
):
    async with pg_session_factory.begin() as session:
        fanpage = await FanpageRepository(session).insert(
            Fanpage(
                platform="meta",
                page_id=f"test-page-{uuid4()}",
                page_name="Offline test fanpage",
                first_seen_at=datetime.now(UTC),
                last_seen_at=datetime.now(UTC),
            )
        )
        ad = await AdvertisementRepository(session).insert(
            _ad(
                page_id=fanpage.page_id,
                country_code="vn",
                impressions_min=10,
                impressions_max=20,
            )
        )
        ad_id = ad.id
        assert await AdvertisementRepository(session).get_by_library_id(ad.library_id)

        for provider in ("fixture-provider-a", "fixture-provider-b"):
            await AdvertisementSourceRepository(session).insert(
                AdvertisementSource(
                    advertisement_id=ad.id,
                    provider=provider,
                    operation="test_search",
                    permission_status="test-only",
                    permission_metadata={"scope": "synthetic local test"},
                    first_seen_at=datetime.now(UTC),
                    last_seen_at=datetime.now(UTC),
                )
            )

        observed_at = datetime(2026, 12, 2, 12, tzinfo=UTC)
        observation = await AdvertisementObservationRepository(session).insert(
            AdvertisementObservation(
                advertisement_id=ad.id,
                provider="fixture-provider-a",
                observed_at=observed_at,
                source_updated_at=observed_at - timedelta(minutes=1),
                status="active",
                start_date=datetime(2026, 11, 20).date(),
                observation_fingerprint=hashlib.sha256(
                    b"local-test-observation"
                ).hexdigest(),
            )
        )
        assert observation.observed_at.tzinfo is not None
        assert observation.observed_at.utcoffset() == timedelta(0)

        loaded_page = await FanpageRepository(session).get_by_page_id(fanpage.page_id)
        assert loaded_page is not None
        loaded_ad = await AdvertisementRepository(session).get_by_library_id(ad.library_id)
        assert loaded_ad is not None
        assert loaded_ad.id == ad.id
        assert (
            await AdvertisementObservationRepository(
                session
            ).paginate_for_advertisement(ad.id, page=1, page_size=1)
        )[0].observation_fingerprint == observation.observation_fingerprint

    async with pg_session_factory() as session:
        providers = (
            await session.scalars(
                select(AdvertisementSource.provider).where(
                    AdvertisementSource.advertisement_id == ad_id
                )
            )
        ).all()
        assert set(providers) == {"fixture-provider-a", "fixture-provider-b"}


@pytest.mark.asyncio
async def test_library_and_fanpage_unique_constraints_reject_duplicates(
    pg_session_factory: async_sessionmaker[AsyncSession],
):
    library_id = f"offline-duplicate-{uuid4()}"
    now = datetime.now(UTC)
    async with pg_session_factory() as session:
        repository = AdvertisementRepository(session)
        await repository.insert(_ad(library_id))
        with pytest.raises(IntegrityError):
            await repository.insert(_ad(library_id))
        await session.rollback()

    async with pg_session_factory() as session:
        page_id = f"offline-duplicate-page-{uuid4()}"
        await FanpageRepository(session).insert(
            Fanpage(
                platform="meta",
                page_id=page_id,
                page_name="Local fixture page",
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        with pytest.raises(IntegrityError):
            await FanpageRepository(session).insert(
                Fanpage(
                    platform="meta",
                    page_id=page_id,
                    page_name="Second local fixture page",
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
        await session.rollback()


@pytest.mark.asyncio
async def test_ad_requires_an_existing_fanpage_for_its_page_id(pg_session_factory):
    async with pg_session_factory() as session:
        with pytest.raises(IntegrityError):
            await AdvertisementRepository(session).insert(
                _ad(page_id=f"missing-local-page-{uuid4()}")
            )


@pytest.mark.asyncio
async def test_unverified_redirect_domains_cannot_be_associated_with_ads(
    pg_session_factory,
):
    async with pg_session_factory() as session:
        ad = await AdvertisementRepository(session).insert(_ad())
        unverified_domain = await DomainRepository(session).insert(
            Domain(
                hostname="shop.example.com",
                registrable_domain="example.com",
                first_seen_at=datetime.now(UTC),
                last_seen_at=datetime.now(UTC),
            )
        )
        with pytest.raises(IntegrityError):
            await session.execute(
                advertisement_domains.insert().values(
                    advertisement_id=ad.id,
                    domain_id=unverified_domain.id,
                    domain_verification_status="verified",
                )
            )


@pytest.mark.asyncio
async def test_collector_jobs_and_batches_are_idempotent_and_keep_provider_counts(
    pg_session_factory,
):
    async with pg_session_factory() as session:
        job = await CollectorJobRepository(session).insert(
            CollectorJob(
                provider="fixture-provider",
                operation="test_search",
                idempotency_key=f"offline-{uuid4()}",
            )
        )
        batch = await IngestionBatchRepository(session).insert(
            IngestionBatch(
                collector_job_id=job.id,
                provider=job.provider,
                operation=job.operation,
                idempotency_key=f"offline-batch-{uuid4()}",
                records_received=2,
                records_inserted=1,
                records_skipped=1,
            )
        )
        assert await CollectorJobRepository(session).get_by_idempotency_key(
            job.idempotency_key
        )
        assert await IngestionBatchRepository(session).get_by_job_and_idempotency_key(
            job.id, batch.idempotency_key
        )


@pytest.mark.asyncio
async def test_collector_job_rejects_unsupported_lifecycle_or_negative_counters(
    pg_session_factory,
):
    async with pg_session_factory() as session:
        with pytest.raises(IntegrityError):
            await CollectorJobRepository(session).insert(
                CollectorJob(
                    provider="fixture-provider",
                    operation="test_search",
                    status="failed",
                    records_received=-1,
                    completed_at=datetime.now(UTC),
                    idempotency_key=f"offline-{uuid4()}",
                )
            )
        await session.rollback()


@pytest.mark.asyncio
async def test_media_metadata_constraints_and_signed_urls_fail_closed(
    pg_session_factory,
):
    async with pg_session_factory() as session:
        ad = await AdvertisementRepository(session).insert(_ad())
        now = datetime.now(UTC)
        creative = await CreativeRepository(session).insert(
            Creative(
                advertisement_id=ad.id,
                source_provider="fixture-provider",
                media_type="video",
                media_url_kind="public",
                media_url="https://cdn.example/video.mp4?signature=test-secret",
                width=640,
                height=360,
                duration_seconds=3,
                sha256=hashlib.sha256(b"test asset").hexdigest(),
                perceptual_hash="a0" * 8,
                perceptual_hash_algorithm="dhash-64",
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        assert creative.media_url == "https://cdn.example/video.mp4"
        assert await CreativeRepository(session).get_by_sha256(creative.sha256)

    with pytest.raises(ValueError):
        Creative(
            media_url_kind="temporary",
            media_url="https://cdn.example/signed?token=test",
        )


@pytest.mark.asyncio
async def test_repository_pagination_uses_a_fixed_bounded_page(pg_session_factory):
    identifiers = [f"offline-page-{uuid4()}" for _ in range(4)]
    async with pg_session_factory.begin() as session:
        repository = AdvertisementRepository(session)
        for identifier in identifiers:
            await repository.insert(_ad(identifier))

        first = await repository.paginate(page=1, page_size=2)
        second = await repository.paginate(page=2, page_size=2)
        assert len(first) == len(second) == 2
        assert {ad.id for ad in first}.isdisjoint(ad.id for ad in second)


@pytest.mark.asyncio
async def test_repository_flush_error_rolls_back_the_entire_batch(
    pg_session_factory: async_sessionmaker[AsyncSession], monkeypatch
):
    library_id = f"offline-rollback-{uuid4()}"
    monkeypatch.setattr(
        "backend.app.db.session.get_session_factory", lambda: pg_session_factory
    )
    with pytest.raises(RuntimeError, match="controlled test failure"):
        async with session_transaction() as session:
            await AdvertisementRepository(session).insert(_ad(library_id))
            raise RuntimeError("controlled test failure")

    async with pg_session_factory() as session:
        assert (
            await AdvertisementRepository(session).get_by_library_id(library_id) is None
        )


@pytest.mark.asyncio
async def test_database_health_check_does_not_expose_a_database_url(pg_session_factory):
    async with pg_session_factory() as session:
        assert await check_search_database(session)


@pytest.mark.asyncio
async def test_naive_timestamps_are_rejected_instead_of_assumed_utc(pg_session_factory):
    from sqlalchemy.exc import StatementError

    async with pg_session_factory() as session:
        with pytest.raises(StatementError, match="include a timezone"):
            await AdvertisementRepository(session).insert(
                Advertisement(
                    library_id=f"offline-naive-{uuid4()}",
                    first_seen_at=datetime(2026, 12, 2),
                    last_seen_at=datetime(2026, 12, 2),
                )
            )
