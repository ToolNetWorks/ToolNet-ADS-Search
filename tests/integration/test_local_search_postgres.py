from __future__ import annotations

import ipaddress
import os
import socket
import time
import unicodedata
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.app.core.exceptions import InsufficientCreditsError
from backend.app.models import (
    Advertisement,
    AdvertisementObservation,
    AdvertisementSource,
    CollectorJob,
    Creative,
    Domain,
    Fanpage,
)
from backend.app.models.domain import advertisement_domains
from backend.app.providers.gateway import GatewayClient
from backend.app.repositories.ad_search import AdSearchRepository, LocalAdSearchCriteria
from backend.app.services.collector import (
    CollectorService,
    IngestAdsRequest,
)
from backend.app.services.search import (
    InvalidPaginationError,
    LocalFirstSearchOrchestrator,
    LocalFirstSearchRequest,
    LocalSearchFilters,
    LocalSearchQuery,
    LocalSearchService,
    LocalSearchTimeoutError,
    SearchService,
    UpstreamAccessContext,
)
from tests.fixtures.collector import (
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


class _CleanupRegistry:
    def __init__(self) -> None:
        self.ad_ids: list[UUID] = []
        self.lib_prefixes: list[str] = []
        self.page_ids: list[str] = []
        self.domain_ids: list[UUID] = []
        self.job_ids: list[UUID] = []


@pytest_asyncio.fixture
async def pg_search_ctx(allow_loopback_pg):
    url = _validate_local_test_url()
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"command_timeout": 20, "statement_cache_size": 0},
    )
    session_maker = async_sessionmaker(
        engine, expire_on_commit=False, autoflush=False
    )
    reg = _CleanupRegistry()
    try:
        yield engine, session_maker, reg
    finally:
        async with session_maker.begin() as cleanup:
            if reg.lib_prefixes:
                for prefix in reg.lib_prefixes:
                    await cleanup.execute(
                        delete(Advertisement).where(
                            Advertisement.library_id.like(f"{prefix}%")
                        )
                    )
            if reg.ad_ids:
                await cleanup.execute(
                    delete(Advertisement).where(Advertisement.id.in_(reg.ad_ids))
                )
            if reg.page_ids:
                await cleanup.execute(
                    delete(Fanpage).where(Fanpage.page_id.in_(reg.page_ids))
                )
            if reg.domain_ids:
                await cleanup.execute(
                    delete(Domain).where(Domain.id.in_(reg.domain_ids))
                )
            if reg.job_ids:
                await cleanup.execute(
                    delete(CollectorJob).where(CollectorJob.id.in_(reg.job_ids))
                )
        await engine.dispose()


async def _seed_fixture_dataset(
    session_maker: async_sessionmaker[AsyncSession],
    reg: _CleanupRegistry,
    *,
    tag: str,
    now: datetime,
) -> dict[str, UUID]:
    ids: dict[str, UUID] = {}
    async with session_maker.begin() as session:
        fp1 = Fanpage(
            platform="meta",
            page_id=f"pg-dep-{tag}",
            page_name="Xưởng Dép Đẹp Sài Gòn",
            page_url="https://www.facebook.com/xuongdep",
            first_seen_at=now - timedelta(days=20),
            last_seen_at=now - timedelta(hours=1),
        )
        fp2 = Fanpage(
            platform="meta",
            page_id=f"pg-gia-dung-{tag}",
            page_name="Đồ Gia Dụng Thông Minh",
            page_url="https://www.facebook.com/dogiadung",
            first_seen_at=now - timedelta(days=15),
            last_seen_at=now - timedelta(hours=2),
        )
        session.add_all([fp1, fp2])
        await session.flush()
        reg.page_ids.extend([fp1.page_id, fp2.page_id])

        d_verified = Domain(
            hostname=f"shop.brandvn-{tag}.com.vn",
            registrable_domain=f"brandvn-{tag}.com.vn",
            verification_status="verified",
            verification_provider="internal-test",
            verification_reference="ref-001",
            first_seen_at=now - timedelta(days=10),
            last_seen_at=now - timedelta(hours=1),
        )
        d_unverified = Domain(
            hostname=f"unverified-{tag}.example.com",
            registrable_domain=f"unverified-{tag}.example.com",
            verification_status="unverified",
            first_seen_at=now - timedelta(days=10),
            last_seen_at=now - timedelta(hours=1),
        )
        session.add_all([d_verified, d_unverified])
        await session.flush()
        reg.domain_ids.extend([d_verified.id, d_unverified.id])

        # 1. Exact Vietnamese NFC ad (active, video, verified domain)
        ad_dep_exact = Advertisement(
            platform="meta",
            library_id=f"lib-{tag}-1",
            page_id=fp1.page_id,
            title="Dép nam quai ngang cao cấp",
            body="Dép nam đi biển chống trượt siêu nhẹ",
            description="Bảo hành 12 tháng",
            cta="Mua ngay",
            landing_url=f"https://{d_verified.hostname}/dep-nam",
            status="active",
            start_date=date(2026, 11, 20),
            end_date=None,
            publisher_platforms=["facebook", "instagram"],
            country_code="VN",
            language="vi",
            category="footwear",
            impressions_min=1000,
            impressions_max=5000,
            first_seen_at=now - timedelta(days=12),
            last_seen_at=now - timedelta(minutes=30),
        )
        # 2. NFD accented ad with extra spaces & Đ/đ
        ad_dep_nfd = Advertisement(
            platform="meta",
            library_id=f"lib-{tag}-2",
            page_id=fp2.page_id,
            title=unicodedata.normalize("NFD", "  Đèn  ngủ  Cảm   ứng  "),
            body=unicodedata.normalize("NFD", "Dép   nam   tặng kèm khi mua combo"),
            description="Khuyến mãi tháng 12",
            status="paused",
            start_date=date(2026, 11, 10),
            end_date=date(2026, 11, 20),  # 11 running days
            publisher_platforms=["facebook"],
            country_code="VN",
            language="vi",
            category="home",
            first_seen_at=now - timedelta(days=22),
            last_seen_at=now - timedelta(hours=2),
        )
        # 3. Cross-field trap (title="Dép", body="nam") + unknown status + missing start_date
        ad_cross_trap = Advertisement(
            platform="meta",
            library_id=f"lib-{tag}-3",
            page_id=fp1.page_id,
            title="Dép",
            body="nam thời trang",
            description=None,
            status="unknown",
            start_date=None,
            end_date=None,
            publisher_platforms=["messenger"],
            country_code="VN",
            language="vi",
            category="footwear",
            first_seen_at=now - timedelta(days=5),
            last_seen_at=now - timedelta(hours=2),  # Tie on last_seen_at with ad 2
        )
        # 4. Word-boundary trap ("Dép namn" / "Nam dép") + inactive status + US country
        ad_boundary_trap = Advertisement(
            platform="meta",
            library_id=f"lib-{tag}-4",
            page_id=None,
            title="Dép namn và nam dép",
            body="Mẫu cũ đã dừng",
            status="inactive",
            start_date=date(2026, 10, 1),
            end_date=date(2026, 10, 5),  # 5 running days
            publisher_platforms=["threads"],
            country_code="US",
            language="en",
            category="footwear",
            first_seen_at=now - timedelta(days=60),
            last_seen_at=now - timedelta(hours=3),
        )
        # 5. Expired source ad (MUST NEVER BE RETURNED)
        ad_expired = Advertisement(
            platform="meta",
            library_id=f"lib-{tag}-expired",
            page_id=fp1.page_id,
            title="Dép nam hết hạn bản quyền",
            body="Dép nam không được phép hiển thị",
            status="active",
            start_date=date(2026, 11, 28),
            country_code="VN",
            language="vi",
            first_seen_at=now - timedelta(days=4),
            last_seen_at=now - timedelta(minutes=10),
        )
        # 6. Multi-source fail-closed ad (Source A valid, Source B revoked!)
        ad_mixed_revoked = Advertisement(
            platform="meta",
            library_id=f"lib-{tag}-mixed-revoked",
            page_id=fp1.page_id,
            title="Dép nam đa nguồn bị thu hồi một nguồn",
            body="Dép nam fail-closed",
            status="active",
            start_date=date(2026, 11, 29),
            country_code="VN",
            language="vi",
            first_seen_at=now - timedelta(days=3),
            last_seen_at=now - timedelta(minutes=5),
        )
        # 7. Multi-source BOTH valid ad
        ad_mixed_valid = Advertisement(
            platform="meta",
            library_id=f"lib-{tag}-mixed-valid",
            page_id=fp1.page_id,
            title="Dép nam đa nguồn hợp lệ",
            body="Dép nam hai nguồn còn hiệu lực",
            status="active",
            start_date=date(2026, 11, 30),
            country_code="VN",
            language="vi",
            first_seen_at=now - timedelta(days=2),
            last_seen_at=now - timedelta(minutes=15),
        )

        all_ads = [
            ad_dep_exact,
            ad_dep_nfd,
            ad_cross_trap,
            ad_boundary_trap,
            ad_expired,
            ad_mixed_revoked,
            ad_mixed_valid,
        ]
        session.add_all(all_ads)
        await session.flush()
        reg.ad_ids.extend([ad.id for ad in all_ads])
        ids.update(
            {
                "exact": ad_dep_exact.id,
                "nfd": ad_dep_nfd.id,
                "cross": ad_cross_trap.id,
                "boundary": ad_boundary_trap.id,
                "expired": ad_expired.id,
                "mixed_revoked": ad_mixed_revoked.id,
                "mixed_valid": ad_mixed_valid.id,
                "verified_domain": d_verified.id,
            }
        )

        # Link verified domain to ad_dep_exact.
        await session.execute(
            advertisement_domains.insert().values(
                advertisement_id=ad_dep_exact.id,
                domain_id=d_verified.id,
                domain_verification_status="verified",
            )
        )

        # Creatives (ad_dep_exact has video from toolzerhub; ad_dep_nfd has image).
        session.add_all(
            [
                Creative(
                    advertisement_id=ad_dep_exact.id,
                    source_provider="toolzerhub",
                    provider_creative_id="cr-1",
                    media_type="video",
                    media_url_kind="public",
                    media_url="https://cdn.example/video.mp4",
                    first_seen_at=now - timedelta(days=1),
                    last_seen_at=now - timedelta(minutes=30),
                ),
                Creative(
                    advertisement_id=ad_dep_nfd.id,
                    source_provider="toolzerhub",
                    provider_creative_id="cr-2",
                    media_type="image",
                    media_url_kind="public",
                    media_url="https://cdn.example/image.jpg",
                    first_seen_at=now - timedelta(days=1),
                    last_seen_at=now - timedelta(hours=2),
                ),
            ]
        )

        # Sources & provenance.
        future = now + timedelta(days=30)
        past = now - timedelta(days=1)
        for ad in (ad_dep_exact, ad_dep_nfd, ad_cross_trap, ad_boundary_trap):
            session.add(
                AdvertisementSource(
                    advertisement_id=ad.id,
                    provider="toolzerhub",
                    operation="search",
                    permission_status="mock_verified",
                    retention_policy="until_expiry",
                    retention_expires_at=future,
                    first_seen_at=ad.first_seen_at,
                    last_seen_at=ad.last_seen_at,
                )
            )
        session.add(
            AdvertisementSource(
                advertisement_id=ad_expired.id,
                provider="toolzerhub",
                operation="search",
                permission_status="mock_verified",
                retention_policy="until_expiry",
                retention_expires_at=past,
                first_seen_at=ad_expired.first_seen_at,
                last_seen_at=ad_expired.last_seen_at,
            )
        )
        session.add_all(
            [
                AdvertisementSource(
                    advertisement_id=ad_mixed_revoked.id,
                    provider="toolzerhub",
                    operation="search",
                    permission_status="mock_verified",
                    retention_policy="allowed",
                    first_seen_at=ad_mixed_revoked.first_seen_at,
                    last_seen_at=ad_mixed_revoked.last_seen_at,
                ),
                AdvertisementSource(
                    advertisement_id=ad_mixed_revoked.id,
                    provider="rapidapi",
                    operation="search",
                    permission_status="revoked",
                    retention_policy="allowed",
                    first_seen_at=ad_mixed_revoked.first_seen_at,
                    last_seen_at=ad_mixed_revoked.last_seen_at,
                ),
                AdvertisementSource(
                    advertisement_id=ad_mixed_valid.id,
                    provider="toolzerhub",
                    operation="search",
                    permission_status="mock_verified",
                    retention_policy="allowed",
                    first_seen_at=ad_mixed_valid.first_seen_at,
                    last_seen_at=ad_mixed_valid.last_seen_at,
                ),
                AdvertisementSource(
                    advertisement_id=ad_mixed_valid.id,
                    provider="rapidapi",
                    operation="search",
                    permission_status="mock_verified",
                    retention_policy="until_expiry",
                    retention_expires_at=future,
                    first_seen_at=ad_mixed_valid.first_seen_at,
                    last_seen_at=ad_mixed_valid.last_seen_at,
                ),
            ]
        )

        # Observation with source_updated_at on ad_dep_exact.
        session.add(
            AdvertisementObservation(
                advertisement_id=ad_dep_exact.id,
                provider="toolzerhub",
                observed_at=ad_dep_exact.last_seen_at,
                source_updated_at=now - timedelta(hours=1),
                status="active",
                source_metadata={"observed_scope": "gateway_miss"},
                observation_fingerprint=f"{uuid4().hex}{uuid4().hex}",
            )
        )
        await session.flush()
    return ids


@pytest.mark.asyncio
async def test_postgres_vietnamese_exact_filters_sorting_keyset_and_source_policy(
    pg_search_ctx,
):
    _, session_maker, reg = pg_search_ctx
    tag = uuid4().hex[:8]
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    await _seed_fixture_dataset(session_maker, reg, tag=tag, now=now)

    policy = make_policy_registry(
        make_storable_policy("toolzerhub", allow_creative_urls=True),
        make_storable_policy("rapidapi", allow_creative_urls=False),
    )
    service = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )

    # 1. Vietnamese unaccented, uppercase, NFC/NFD, Đ/đ, extra spaces & policy enforcement:
    # Clean dead redundant `if False` branch in test helper call
    for q_str in (
        "Dép nam",
        "dep nam",
        "DÉP NAM",
        unicodedata.normalize("NFD", "  Dép   nam "),
    ):
        res = await service.search(LocalSearchQuery(keyword=q_str))
        returned_libs = {item.library_id for item in res.items}
        # Expired & mixed-revoked must NEVER leak!
        assert f"lib-{tag}-expired" not in returned_libs
        assert f"lib-{tag}-mixed-revoked" not in returned_libs
        # Valid ads (exact, nfd, cross, mixed-valid) must match!
        assert {
            f"lib-{tag}-1",
            f"lib-{tag}-2",
            f"lib-{tag}-3",
            f"lib-{tag}-mixed-valid",
        } <= returned_libs

    # Đ/đ and NFD matching ("den ngu" finds "Đèn ngủ Cảm ứng" in NFD!)
    den_res = await service.search(LocalSearchQuery(keyword="den ngu"))
    assert f"lib-{tag}-2" in {item.library_id for item in den_res.items}

    # 2. Fanpage, Library ID, Page ID, Verified domain search:
    page_res = await service.search(LocalSearchQuery(keyword="xuong dep sai gon"))
    assert f"lib-{tag}-1" in {item.library_id for item in page_res.items}

    lib_res = await service.search(LocalSearchQuery(keyword=f"lib-{tag}-2"))
    assert [item.library_id for item in lib_res.items] == [f"lib-{tag}-2"]

    page_id = f"pg-dep-{tag}"
    page_id_res = await service.search(LocalSearchQuery(keyword=page_id))
    assert page_id_res.items
    assert all(item.page_id == page_id for item in page_id_res.items)

    domain_res = await service.search(LocalSearchQuery(keyword=f"brandvn-{tag}.com.vn"))
    assert [item.library_id for item in domain_res.items] == [f"lib-{tag}-1"]

    # 3. Exact phrase rejects cross-field & word-boundary false positives:
    exact_res = await service.search(
        LocalSearchQuery(keyword="Dép nam", mode="exact", exact_match=True)
    )
    exact_libs = {item.library_id for item in exact_res.items}
    assert f"lib-{tag}-1" in exact_libs
    assert f"lib-{tag}-2" in exact_libs
    assert f"lib-{tag}-3" not in exact_libs  # Cross-field trap rejected!
    assert f"lib-{tag}-4" not in exact_libs  # Word-boundary/order trap rejected!

    # 4. Filters: unknown is NOT treated as inactive; verified_domain excludes unverified!
    inactive_res = await service.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(active_status="inactive", category="footwear")
        )
    )
    inactive_libs = {item.library_id for item in inactive_res.items}
    assert f"lib-{tag}-4" in inactive_libs
    assert f"lib-{tag}-3" not in inactive_libs  # status='unknown' must NOT be inactive!

    unknown_res = await service.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(active_status="unknown", page_id=f"pg-dep-{tag}")
        )
    )
    assert [item.library_id for item in unknown_res.items] == [f"lib-{tag}-3"]

    unverified_domain_res = await service.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(verified_domain=f"unverified-{tag}.example.com")
        )
    )
    assert unverified_domain_res.returned_count == 0

    combined_res = await service.search(
        LocalSearchQuery(
            keyword="dep nam",
            filters=LocalSearchFilters(
                country="VN",
                language="vi",
                platform="meta",
                publisher_platforms=["instagram"],
                media_type="video",
                active_status="active",
                verified_domain=f"brandvn-{tag}.com.vn",
                start_date_from=date(2026, 11, 15),
                start_date_to=date(2026, 11, 25),
                min_running_days=10,
            ),
        )
    )
    assert [item.library_id for item in combined_res.items] == [f"lib-{tag}-1"]
    assert combined_res.items[0].running_days == 13
    assert combined_res.items[0].source_updated_at == now - timedelta(hours=1)

    # 5. Sorting & NULLS LAST & Keyset Pagination with ties:
    # Restrict to pg-dep-{tag} (has ads 1, 3, mixed_valid: start_dates Nov 20, None, Nov 30).
    p1 = await service.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(page_id=f"pg-dep-{tag}"),
            sort_by="start_date",
            sort_direction="asc",
            page_size=2,
        )
    )
    assert [item.library_id for item in p1.items] == [
        f"lib-{tag}-1",
        f"lib-{tag}-mixed-valid",
    ]
    assert p1.has_more is True
    assert p1.next_cursor is not None

    p2 = await service.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(page_id=f"pg-dep-{tag}"),
            sort_by="start_date",
            sort_direction="asc",
            page_size=2,
            cursor=p1.next_cursor,
        )
    )
    assert [item.library_id for item in p2.items] == [f"lib-{tag}-3"]
    assert p2.items[0].start_date is None
    assert p2.items[0].running_days is None  # NULL stays None, never 0!
    assert p2.has_more is False
    assert p2.next_cursor is None

    # Wrong query with valid cursor raises InvalidPaginationError.
    with pytest.raises(InvalidPaginationError):
        await service.search(
            LocalSearchQuery(
                keyword="Dép nam",
                filters=LocalSearchFilters(page_id=f"pg-dep-{tag}"),
                sort_by="start_date",
                sort_direction="asc",
                cursor=p1.next_cursor,
            )
        )

    # Revoking rapidapi in registry immediately hides mixed_valid ad too!
    revoked_registry = make_policy_registry(
        make_storable_policy("toolzerhub", allow_creative_urls=True)
    )
    revoked_service = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=revoked_registry,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    after_revoke = await revoked_service.search(
        LocalSearchQuery(keyword=f"lib-{tag}-mixed-valid")
    )
    assert after_revoke.returned_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("exact", [False, True])
async def test_local_search_retrieves_and_filters_authorized_dco_variant_text(
    pg_search_ctx, exact: bool
):
    _, session_maker, reg = pg_search_ctx
    tag = uuid4().hex[:8]
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    page_id = f"pg-variant-{tag}"
    library_ids = (f"variant-hit-{tag}", f"variant-mention-{tag}")
    async with session_maker.begin() as session:
        session.add(
            Fanpage(
                platform="meta",
                page_id=page_id,
                page_name="Variant test shop",
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        await session.flush()
        reg.page_ids.append(page_id)
        for library_id, title, body in (
            (
                library_ids[0],
                "{{product.name}}",
                "Mua ngay, giao toàn quốc.",
            ),
            (
                library_ids[1],
                "Quần jogger kaki",
                "Dễ dàng phối đồ với áo thun khi xuống phố.",
            ),
        ):
            ad = Advertisement(
                platform="meta",
                library_id=library_id,
                page_id=page_id,
                title=title,
                body=body,
                status="active",
                country_code="VN",
                language="vi",
                first_seen_at=now,
                last_seen_at=now,
            )
            session.add(ad)
            await session.flush()
            reg.ad_ids.append(ad.id)
            session.add(
                AdvertisementSource(
                    advertisement_id=ad.id,
                    provider="toolzerhub",
                    operation="search",
                    permission_status="mock_verified",
                    retention_policy="until_expiry",
                    retention_expires_at=now + timedelta(days=30),
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
            variant_title = (
                "Áo Thun Cổ Tròn Logo Yamaha"
                if library_id == library_ids[0]
                else "Quần jogger kaki nam"
            )
            variant_body = (
                "Sản phẩm áo thun chính hãng."
                if library_id == library_ids[0]
                else body
            )
            session.add(
                AdvertisementObservation(
                    advertisement_id=ad.id,
                    provider="toolzerhub",
                    observed_at=now,
                    source_metadata={
                        "ad_transparency": {
                            "creative_variants": [
                                {"title": variant_title, "body": variant_body}
                            ]
                        }
                    },
                    observation_fingerprint=uuid4().hex * 2,
                )
            )

    service = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=make_policy_registry(
            make_storable_policy("toolzerhub", allow_creative_urls=True)
        ),
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    query = LocalSearchQuery(
        keyword="Áo Thun",
        mode="exact" if exact else "keyword",
        exact_match=exact,
        page_size=10,
    )
    result = await service.search(query)
    assert [item.library_id for item in result.items] == [library_ids[0]]


@pytest.mark.asyncio
async def test_postgres_end_to_end_orchestration_collector_mode_a_and_dedup(
    pg_search_ctx,
):
    _, session_maker, reg = pg_search_ctx
    tag = uuid4().hex[:8]
    reg.lib_prefixes.append(f"orch-{tag}-")
    reg.page_ids.append(f"orch-pg-{tag}")

    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    policy = make_policy_registry(make_storable_policy("toolzerhub"))
    settings = make_local_search_settings(
        ads_live_requests_enabled=True,
        collector_enabled=True,
        local_search_min_results=5,
        local_search_max_upstream_pages=1,
    )

    events: list[str] = []
    gateway_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        events.append("gateway_http")
        gateway_calls.append(request)
        items = [
            make_normalized_ad(
                f"orch-{tag}-1",
                page_id=f"orch-pg-{tag}",
                page_name="Shop Orchestration VN",
                title=f"Sản phẩm {tag} đặc biệt",
                body="Hàng mới về",
            ).model_dump(),
            make_normalized_ad(
                f"orch-{tag}-2",
                page_id=f"orch-pg-{tag}",
                page_name="Shop Orchestration VN",
                title=f"Sản phẩm {tag} bản 2",
                body="Hàng mới về",
            ).model_dump(),
        ]
        return gateway_response(items, cache="miss")

    local_service = LocalSearchService(
        settings=settings,
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    search_service = SearchService(
        GatewayClient(settings, httpx.MockTransport(handler))
    )
    collector_service = CollectorService(
        settings=settings,
        policy_registry=policy,
        session_factory=session_maker.begin,
    )
    orchestrator = LocalFirstSearchOrchestrator(
        local_service=local_service,
        search_service=search_service,
        collector_service=collector_service,
        settings=settings,
    )

    # 1. Empty local DB -> AUTO calls 1 mock Gateway request -> ingests via Mode A -> returns 'gateway'.
    resp1 = await orchestrator.search(
        LocalFirstSearchRequest(
            query=LocalSearchQuery(keyword=f"San pham {tag}"),
            execution_mode="auto",
            upstream_access=make_granted_upstream_access(remaining_customer_budget=1),
            idempotency_key=f"orch-job-{tag}",
        )
    )
    assert len(gateway_calls) == 1
    assert resp1.data_source == "gateway"
    assert resp1.upstream_attempted is True
    assert resp1.upstream_status == "succeeded"
    assert resp1.gateway_cache_state == "miss"
    assert resp1.returned_count == 2
    assert {item.library_id for item in resp1.items} == {
        f"orch-{tag}-1",
        f"orch-{tag}-2",
    }

    # Verify CollectorJob was persisted with gateway_requests_made=0 (Mode A!).
    async with session_maker() as session:
        jobs = (
            await session.execute(
                text(
                    "SELECT id FROM collector_jobs "
                    "WHERE idempotency_key LIKE :prefix"
                ),
                {"prefix": f"local-first:orch-job-{tag}%"},
            )
        ).scalars().all()
        reg.job_ids.extend(jobs)
        assert len(jobs) == 1

    # 2. Local-only search finds ingested rows with 0 Gateway calls and NO fake cache hit.
    resp_local = await orchestrator.search(
        LocalFirstSearchRequest(
            query=LocalSearchQuery(keyword=f"San pham {tag}"),
            execution_mode="local_only",
        )
    )
    assert len(gateway_calls) == 1
    assert resp_local.data_source == "local"
    assert resp_local.upstream_attempted is False
    assert resp_local.gateway_cache_state is None
    assert resp_local.returned_count == 2

    # 3. REFRESH with 0 budget fails closed with 0 extra Gateway calls; with budget=1 updates without duplicating!
    with pytest.raises(InsufficientCreditsError):
        await orchestrator.search(
            LocalFirstSearchRequest(
                query=LocalSearchQuery(keyword=f"San pham {tag}"),
                execution_mode="refresh",
                upstream_access=UpstreamAccessContext(
                    authorized=True,
                    remaining_customer_budget=0,
                    provider_quota_available=True,
                ),
            )
        )
    assert len(gateway_calls) == 1

    resp_refresh = await orchestrator.search(
        LocalFirstSearchRequest(
            query=LocalSearchQuery(keyword=f"San pham {tag}"),
            execution_mode="refresh",
            upstream_access=make_granted_upstream_access(remaining_customer_budget=1),
            idempotency_key=f"orch-refresh-{tag}",
        )
    )
    assert len(gateway_calls) == 2
    assert resp_refresh.data_source == "hybrid"
    assert resp_refresh.returned_count == 2  # Deduplicated by (platform, library_id)!
    async with session_maker() as session:
        refresh_jobs = (
            await session.execute(
                text(
                    "SELECT id FROM collector_jobs "
                    "WHERE idempotency_key LIKE :prefix"
                ),
                {"prefix": f"local-first:orch-refresh-{tag}%"},
            )
        ).scalars().all()
        reg.job_ids.extend(refresh_jobs)


@pytest.mark.asyncio
async def test_postgres_query_timeout_and_transaction_rollback(pg_search_ctx):
    _, session_maker, reg = pg_search_ctx
    tag = uuid4().hex[:8]
    lib_id = f"timeout-{tag}"
    reg.lib_prefixes.append(lib_id)

    # 1. Verify statement_timeout raises LocalSearchTimeoutError cleanly.
    @asynccontextmanager
    async def slow_tx():
        async with session_maker.begin() as session:
            await session.execute(
                text("SELECT set_config('statement_timeout', '5', true)")
            )
            await session.execute(text("SELECT pg_sleep(0.05)"))
            yield session

    timeout_service = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=make_policy_registry(make_storable_policy()),
        session_factory=slow_tx,
        query_timeout_ms=5,
    )
    with pytest.raises(LocalSearchTimeoutError):
        await timeout_service.search(LocalSearchQuery(keyword="dep"))

    # 2. Verify transaction rollback leaves zero committed test writes on failure.
    with pytest.raises(RuntimeError, match="controlled rollback"):
        async with session_maker.begin() as session:
            session.add(
                Advertisement(
                    platform="meta",
                    library_id=lib_id,
                    title="Should roll back",
                    first_seen_at=datetime.now(UTC),
                    last_seen_at=datetime.now(UTC),
                )
            )
            await session.flush()
            raise RuntimeError("controlled rollback")

    async with session_maker() as session:
        count = await session.scalar(
            text("SELECT count(*) FROM advertisements WHERE library_id = :lid"),
            {"lid": lib_id},
        )
        assert count == 0


@pytest.mark.asyncio
async def test_postgres_benchmark_and_explain_analyze_on_synthetic_dataset(
    pg_search_ctx,
):
    engine, session_maker, reg = pg_search_ctx
    tag = uuid4().hex[:8]
    prefix = f"bench-{tag}-"
    page_id = f"bench-pg-{tag}"
    reg.lib_prefixes.append(prefix)
    reg.page_ids.append(page_id)

    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    policy = make_policy_registry(make_storable_policy("toolzerhub"))
    settings = make_local_search_settings(collector_enabled=True, collector_batch_size=500)
    collector = CollectorService(
        settings=settings,
        policy_registry=policy,
        session_factory=session_maker.begin,
    )

    total_rows = 4000
    num_pages = 400
    ads_payload = []
    for idx in range(total_rows):
        p_id = f"{page_id}-{idx % num_pages:03d}"
        if idx == 123:
            title = "Dép nam thương hiệu độc quyền XyzBrand"
            body = "Sản phẩm chính hãng xyzbrand cao cấp"
        elif idx % 20 == 0:
            title = f"Dép nam quai ngang mẫu {idx}"
            body = "Dép nam siêu nhẹ chống nước đi biển"
        elif idx % 7 == 0:
            title = f"Đèn ngủ để bàn mẫu {idx}"
            body = "Đồ gia dụng tiện ích phòng ngủ"
        else:
            title = f"Áo thun cotton basic mã {idx}"
            body = f"Thời trang nam nữ giá tốt số {idx}"
        ads_payload.append(
            make_normalized_ad(
                f"{prefix}{idx:05d}",
                page_id=p_id,
                page_name=f"Xưởng Thời Trang Việt Nam {idx % num_pages}",
                title=title,
                body=body,
                start_date="2026-11-15",
            )
        )
    for p_idx in range(num_pages):
        reg.page_ids.append(f"{page_id}-{p_idx:03d}")

    ingest_res = await collector.ingest_ads(
        IngestAdsRequest(
            ads=ads_payload,
            provider="toolzerhub",
            country_code="VN",
            cache_state="miss",
            response_received_at=now,
            batch_size=500,
        )
    )
    reg.job_ids.append(ingest_res.job_id)
    assert ingest_res.counts.records_inserted == total_rows

    # Flush GIN pending lists and refresh planner statistics on the 4,000 rows.
    async with engine.connect() as raw_conn:
        autocommit_conn = await raw_conn.execution_options(isolation_level="AUTOCOMMIT")
        await autocommit_conn.execute(
            text("VACUUM ANALYZE advertisements, fanpages, advertisement_sources")
        )

    # 1. Measure SQL query count & wall latency on page_size=20 and page_size=100 (O(1) queries!).
    service = LocalSearchService(
        settings=settings,
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    sql_count = 0

    def count_queries(conn, cursor, statement, parameters, context, executemany):
        nonlocal sql_count
        sql_count += 1

    event.listen(engine.sync_engine, "before_cursor_execute", count_queries)
    try:
        sql_count = 0
        t0 = time.perf_counter()
        res_20 = await service.search(
            LocalSearchQuery(keyword="dep nam", page_size=20)
        )
        ms_20 = (time.perf_counter() - t0) * 1000
        queries_20 = sql_count

        sql_count = 0
        t1 = time.perf_counter()
        res_100 = await service.search(
            LocalSearchQuery(keyword="dep nam", page_size=100)
        )
        ms_100 = (time.perf_counter() - t1) * 1000
        queries_100 = sql_count
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count_queries)

    assert res_20.returned_count == 20
    assert res_20.has_more is True
    assert res_100.returned_count == 100
    assert queries_20 == queries_100 <= 6  # set_config + search + 4 batch hydrations = 6 O(1)!
    assert ms_20 < 1000
    assert ms_100 < 1500
    print(
        f"\n[BENCHMARK] total_rows={total_rows} "
        f"page20=(queries={queries_20}, ms={ms_20:.2f}) "
        f"page100=(queries={queries_100}, ms={ms_100:.2f})"
    )

    # 2. Verify real EXPLAIN ANALYZE plan on selective & broad queries!
    async with session_maker() as session:
        repo = AdSearchRepository(session)
        # Selective FTS query naturally uses GIN index without disabling seqscan.
        selective_stmt = repo._build_search_statement(
            LocalAdSearchCriteria(
                permitted_providers=frozenset({"toolzerhub"}),
                evaluated_at=now,
                keyword="xyzbrand",
                normalized_keyword="xyzbrand",
                sort_by="relevance",
                sort_direction="desc",
                page_size=20,
            )
        )
        selective_compiled = selective_stmt.compile(
            dialect=engine.dialect, compile_kwargs={"literal_binds": True}
        )
        selective_plan = "\n".join(
            (
                await session.execute(
                    text(f"EXPLAIN (ANALYZE, BUFFERS) {selective_compiled}")
                )
            ).scalars().all()
        )
        print(f"\n[EXPLAIN ANALYZE selective FTS 'xyzbrand']\n{selective_plan}")
        assert "ix_advertisements_search_vector" in selective_plan
        assert "ix_fanpages_page_name_fts" in selective_plan
        assert "ix_advertisements_library_id" in selective_plan
        assert "ix_advertisements_title_norm_trgm" in selective_plan

        # Exact library_id lookup naturally uses B-tree index!
        id_stmt = repo._build_search_statement(
            LocalAdSearchCriteria(
                permitted_providers=frozenset({"toolzerhub"}),
                evaluated_at=now,
                keyword=f"{prefix}00123",
                normalized_keyword=f"{prefix}00123",
                sort_by="relevance",
                sort_direction="desc",
                page_size=20,
            )
        )
        id_compiled = id_stmt.compile(
            dialect=engine.dialect, compile_kwargs={"literal_binds": True}
        )
        id_plan = "\n".join(
            (
                await session.execute(
                    text(f"EXPLAIN (ANALYZE, BUFFERS) {id_compiled}")
                )
            ).scalars().all()
        )
        print(f"\n[EXPLAIN ANALYZE library_id]\n{id_plan}")
        assert "ix_advertisements_library_id" in id_plan

        # Multi-word FTS query ('dep nam') with SSD random_page_cost=1.1 uses GIN indexes cleanly.
        await session.execute(text("SET LOCAL random_page_cost = 1.1"))
        broad_stmt = repo._build_search_statement(
            LocalAdSearchCriteria(
                permitted_providers=frozenset({"toolzerhub"}),
                evaluated_at=now,
                keyword="dep nam",
                normalized_keyword="dep nam",
                sort_by="relevance",
                sort_direction="desc",
                page_size=20,
            )
        )
        broad_compiled = broad_stmt.compile(
            dialect=engine.dialect, compile_kwargs={"literal_binds": True}
        )
        broad_plan = "\n".join(
            (
                await session.execute(
                    text(f"EXPLAIN (ANALYZE, BUFFERS) {broad_compiled}")
                )
            ).scalars().all()
        )
        print(f"\n[EXPLAIN ANALYZE broad 'dep nam' (random_page_cost=1.1)]\n{broad_plan}")
        assert "ix_advertisements_search_vector" in broad_plan


@pytest.mark.asyncio
async def test_local_product_synonyms_keep_material_and_reject_accent_homophones(pg_search_ctx):
    _, sessions, cleanup = pg_search_ctx
    tag = uuid4().hex[:8]
    now = datetime.now(UTC)
    await _seed_fixture_dataset(sessions, cleanup, tag=tag, now=now)
    copies = {
        f"lib-{tag}-1": "Bóp nam da bò thật",
        f"lib-{tag}-2": "Vì da nhạy cảm nên dùng kem",
        f"lib-{tag}-3": "Vi da co ngan the",
    }
    async with sessions.begin() as db:
        records = await db.scalars(select(Advertisement).where(Advertisement.library_id.in_(copies)))
        for record in records:
            record.title = copies[record.library_id]
    service = LocalSearchService(settings=make_local_search_settings(),
        policy_registry=make_policy_registry(make_storable_policy("toolzerhub"), make_storable_policy("rapidapi")),
        session_factory=sessions.begin, clock=lambda: now)
    for keyword in ("Ví da", "vi da", "Bóp da"):
        result = await service.search(LocalSearchQuery(keyword=keyword))
        assert {ad.library_id for ad in result.items if ad.library_id in copies} == {
            f"lib-{tag}-1", f"lib-{tag}-3",
        }
