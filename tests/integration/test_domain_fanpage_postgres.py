from __future__ import annotations

import ipaddress
import os
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, event, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.models import (
    Advertisement,
    AdvertisementSource,
    CollectorJob,
    Creative,
    CreativeGroup,
    CreativeGroupMember,
    Domain,
    Fanpage,
)
from backend.app.models.domain import advertisement_domains
from backend.app.services.analytics import (
    AmbiguousFanpageError,
    DomainAnalyzerService,
    DomainNotFoundError,
    ExcludedDomainError,
    FanpageAnalyzerService,
    FanpageNotFoundError,
    RelatedAdsService,
)
from backend.app.services.analytics.duplicate import DuplicateDetectionService
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.search import (
    LocalSearchFilters,
    LocalSearchQuery,
    LocalSearchService,
)
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.fixtures.local_search import make_local_search_settings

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


class _AnalyticsCleanup:
    def __init__(self) -> None:
        self.ad_ids: list[UUID] = []
        self.lib_prefixes: list[str] = []
        self.page_ids: list[str] = []
        self.domain_ids: list[UUID] = []
        self.group_ids: list[UUID] = []
        self.job_ids: list[UUID] = []


@pytest_asyncio.fixture
async def pg_ctx(allow_loopback_pg):
    url = _validate_local_test_url()
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"command_timeout": 30, "statement_cache_size": 0},
    )
    session_maker = async_sessionmaker(
        engine, expire_on_commit=False, autoflush=False
    )
    reg = _AnalyticsCleanup()
    try:
        yield engine, session_maker, reg
    finally:
        async with session_maker.begin() as cleanup:
            prefix_ad_ids: list[UUID] = []
            for prefix in reg.lib_prefixes:
                found = list(
                    (
                        await cleanup.scalars(
                            select(Advertisement.id).where(
                                Advertisement.library_id.like(f"{prefix}%")
                            )
                        )
                    ).all()
                )
                prefix_ad_ids.extend(found)
            all_ad_ids = sorted(set(reg.ad_ids + prefix_ad_ids))
            if all_ad_ids:
                touched_groups = list(
                    (
                        await cleanup.scalars(
                            select(CreativeGroupMember.group_id)
                            .where(
                                CreativeGroupMember.advertisement_id.in_(all_ad_ids)
                            )
                            .distinct()
                        )
                    ).all()
                )
                reg.group_ids.extend(touched_groups)
                await cleanup.execute(
                    delete(Advertisement).where(Advertisement.id.in_(all_ad_ids))
                )
            if reg.group_ids:
                await cleanup.execute(
                    delete(CreativeGroup).where(
                        CreativeGroup.id.in_(sorted(set(reg.group_ids)))
                    )
                )
            if reg.domain_ids:
                await cleanup.execute(
                    delete(Domain).where(Domain.id.in_(sorted(set(reg.domain_ids))))
                )
            if reg.page_ids:
                await cleanup.execute(
                    delete(Fanpage).where(
                        Fanpage.page_id.in_(sorted(set(reg.page_ids)))
                    )
                )
            if reg.job_ids:
                await cleanup.execute(
                    delete(CollectorJob).where(
                        CollectorJob.id.in_(sorted(set(reg.job_ids)))
                    )
                )
        await engine.dispose()


def _make_tx(session_maker: async_sessionmaker[AsyncSession]):
    @asynccontextmanager
    async def _tx() -> AsyncIterator[AsyncSession]:
        async with session_maker.begin() as session:
            yield session

    return _tx


@pytest_asyncio.fixture
async def pg_namesake_ctx(pg_ctx):
    """Keep deterministic search names private to one rollback-only transaction."""

    engine, _, reg = pg_ctx
    async with engine.connect() as connection:
        transaction = await connection.begin()
        session_maker = async_sessionmaker(
            bind=connection,
            expire_on_commit=False,
            autoflush=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            yield session_maker, reg
        finally:
            await transaction.rollback()


async def _upsert_fanpage(
    session: AsyncSession,
    reg: _AnalyticsCleanup,
    *,
    platform: str = "meta",
    page_id: str,
    page_name: str,
    page_url: str | None = None,
    avatar_url: str | None = None,
    followers: int | None = None,
    likes: int | None = None,
    observed_at: datetime,
) -> None:
    reg.page_ids.append(page_id)
    await session.execute(
        pg_insert(Fanpage)
        .values(
            id=uuid4(),
            platform=platform,
            page_id=page_id,
            page_name=page_name,
            page_name_normalized=None,
            page_url=page_url,
            avatar_url=avatar_url,
            followers=followers,
            likes=likes,
            first_seen_at=observed_at,
            last_seen_at=observed_at,
        )
        .on_conflict_do_nothing(index_elements=["platform", "page_id"])
    )
    # Trigger ORM normalization or update page_name_normalized cleanly via SQL update / ORM add.
    fp = await session.scalar(
        select(Fanpage).where(Fanpage.platform == platform, Fanpage.page_id == page_id)
    )
    if fp is not None:
        fp.page_name = page_name


async def _add_ad_with_domain(
    session: AsyncSession,
    reg: _AnalyticsCleanup,
    *,
    library_id: str,
    platform: str = "meta",
    page_id: str | None,
    title: str,
    status: str,
    start_date: date | None,
    observed_at: datetime,
    provider: str = "toolzerhub",
    permission_status: str = "allowed",
    retention_policy: str = "allowed",
    retention_expires_at: datetime | None = None,
    landing_url: str | None = None,
    media_type: str = "image",
    sha256: str | None = None,
    country_code: str | None = "VN",
    domain_links: tuple[tuple[str, str, str], ...] = (),
) -> UUID:
    ad_id = uuid4()
    reg.ad_ids.append(ad_id)
    ad = Advertisement(
        id=ad_id,
        platform=platform,
        library_id=library_id,
        page_id=page_id,
        title=title,
        body=f"Noi dung {title}",
        status=status,
        start_date=start_date,
        landing_url=landing_url,
        country_code=country_code,
        language="vi",
        first_seen_at=observed_at,
        last_seen_at=observed_at,
    )
    session.add(ad)
    session.add(
        AdvertisementSource(
            id=uuid4(),
            advertisement_id=ad_id,
            provider=provider,
            operation="search",
            permission_status=permission_status,
            retention_policy=retention_policy,
            retention_expires_at=retention_expires_at,
            first_seen_at=observed_at,
            last_seen_at=observed_at,
        )
    )
    session.add(
        Creative(
            id=uuid4(),
            advertisement_id=ad_id,
            source_provider=provider,
            media_type=media_type,
            sha256=sha256,
            first_seen_at=observed_at,
            last_seen_at=observed_at,
        )
    )
    await session.flush()

    for hostname, reg_domain, ver_status in domain_links:
        existing_dom = await session.scalar(
            select(Domain).where(Domain.hostname == hostname)
        )
        if existing_dom is None:
            dom_id = uuid4()
            reg.domain_ids.append(dom_id)
            existing_dom = Domain(
                id=dom_id,
                hostname=hostname,
                registrable_domain=reg_domain,
                verification_status=ver_status,
                verification_provider="offline-verifier" if ver_status == "verified" else None,
                verification_reference="task08-ref" if ver_status == "verified" else None,
                first_seen_at=observed_at,
                last_seen_at=observed_at,
            )
            session.add(existing_dom)
            await session.flush()
        else:
            reg.domain_ids.append(existing_dom.id)

        if ver_status == "verified":
            await session.execute(
                pg_insert(advertisement_domains)
                .values(
                    advertisement_id=ad_id,
                    domain_id=existing_dom.id,
                    domain_verification_status="verified",
                )
                .on_conflict_do_nothing(
                    index_elements=["advertisement_id", "domain_id"]
                )
            )
    return ad_id


@pytest.mark.asyncio
async def test_pg_fanpage_vietnamese_namesakes_url_lookup_and_no_speculation(pg_namesake_ctx):
    session_maker, reg = pg_namesake_ctx
    now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    registry = make_policy_registry(make_storable_policy("toolzerhub"))
    tag = uuid4().hex[:6]
    # Randomness belongs in identities/URLs, never in pg_trgm search text.
    namesake_name = "Cửa Hàng ĐỒ GỖ"
    unrelated_name = "Giày Nam Hà Nội"
    namesake_query = "cua hang do go"

    pid_a = f"001{tag}a"
    pid_b = f"001{tag}b"
    pid_url = f"10006483920{int(tag, 16) % 10000:04d}"

    async with session_maker.begin() as s:
        await _upsert_fanpage(
            s,
            reg,
            page_id=pid_a,
            page_name=namesake_name,
            page_url=f"https://www.facebook.com/DoGoDep{tag}",
            followers=12500,
            likes=12000,
            observed_at=now - timedelta(hours=2),
        )
        await _upsert_fanpage(
            s,
            reg,
            page_id=pid_b,
            page_name=namesake_name,
            followers=None,
            likes=None,
            observed_at=now - timedelta(hours=1),
        )
        await _upsert_fanpage(
            s,
            reg,
            page_id=pid_url,
            page_name=unrelated_name,
            page_url=f"https://www.facebook.com/GiayNamHN{tag}/",
            observed_at=now,
        )

        # Stats check: pid_a has 1 active new (start_date today), 1 inactive, 1 unknown, 1 missing start_date (MUST NOT count as new_5d!).
        await _add_ad_with_domain(
            s,
            reg,
            library_id=f"fp-{tag}-1",
            page_id=pid_a,
            title="Bàn gỗ óc chó",
            status="active",
            start_date=now.date(),
            observed_at=now,
        )
        await _add_ad_with_domain(
            s,
            reg,
            library_id=f"fp-{tag}-2",
            page_id=pid_a,
            title="Ghế gỗ sồi",
            status="inactive",
            start_date=now.date() - timedelta(days=20),
            observed_at=now,
        )
        await _add_ad_with_domain(
            s,
            reg,
            library_id=f"fp-{tag}-3",
            page_id=pid_a,
            title="Tủ gỗ trang trí",
            status="unknown",
            start_date=None,
            observed_at=now,
        )
        await _add_ad_with_domain(
            s,
            reg,
            library_id=f"fp-{tag}-4",
            page_id=pid_b,
            title="Kệ tivi gỗ",
            status="paused",
            start_date=now.date() - timedelta(days=10),
            observed_at=now,
        )
        await _add_ad_with_domain(
            s,
            reg,
            library_id=f"fp-{tag}-5",
            page_id=pid_url,
            title="Giày lười nam",
            status="active",
            start_date=now.date() - timedelta(days=2),
            observed_at=now,
        )

    svc = FanpageAnalyzerService(
        settings=make_local_search_settings(),
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
        clock=lambda: now,
    )

    # 1. Accent-insensitive Vietnamese search returns BOTH namesakes distinctly without merging!
    p1 = await svc.search_fanpages(namesake_query, page_size=1)
    assert len(p1.items) == 1 and p1.has_more and p1.next_cursor
    p2 = await svc.search_fanpages(
        namesake_query, page_size=1, cursor=p1.next_cursor
    )
    assert len(p2.items) == 1 and not p2.has_more
    found_ids = {p1.items[0].page_id, p2.items[0].page_id}
    assert found_ids == {pid_a, pid_b}

    with pytest.raises(AmbiguousFanpageError):
        await svc.analyze_fanpage(namesake_name)

    # 2. Exact lookup by string page_id preserves leading zeros & statistics accuracy.
    detail_a = await svc.get_fanpage(pid_a)
    assert detail_a.page_id == pid_a
    assert detail_a.followers == 12500 and detail_a.likes == 12000
    assert detail_a.founded_at is None
    assert detail_a.total_observed_ads == 3
    assert detail_a.active_ads == 1
    assert detail_a.stopped_ads == 1
    assert detail_a.unknown_status_ads == 1
    assert detail_a.new_ads_5d == 1  # start_date=None ad excluded!
    assert detail_a.statistics.ads_with_start_date_count == 2

    detail_b = await svc.get_fanpage(pid_b)
    assert detail_b.followers is None and detail_b.likes is None
    assert detail_b.stopped_ads == 1  # paused

    # 3. Facebook profile URL & slug URL lookup work strictly offline.
    by_profile = await svc.analyze_fanpage(
        f"https://m.facebook.com/profile.php?id={pid_url}&ref=ad"
    )
    assert by_profile.page_id == pid_url

    by_slug = await svc.analyze_fanpage(f"https://www.facebook.com/GiayNamHN{tag}/")
    assert by_slug.page_id == pid_url


@pytest.mark.asyncio
async def test_pg_domain_psl_unverified_multiprovider_and_revocation(pg_ctx):
    _, session_maker, reg = pg_ctx
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    registry = make_policy_registry(
        make_storable_policy("toolzerhub"),
        make_storable_policy("serpapi"),
    )
    tag = uuid4().hex[:6]
    reg.lib_prefixes.append(f"dm-{tag}-")

    # Multi-provider ingestion of the same advertisement identity (toolzerhub + serpapi -> 1 identity).
    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
    )
    pid_shared = f"dm-fp-{tag}"
    reg.page_ids.append(pid_shared)
    for prov, offset in (("toolzerhub", 0), ("serpapi", 1)):
        res = await collector.ingest_ads(
            IngestAdsRequest(
                provider=prov,
                response_received_at=now + timedelta(minutes=offset),
                source_observed_at=now + timedelta(minutes=offset),
                ads=[
                    make_normalized_ad(
                        provider=prov,
                        library_id=f"dm-{tag}-multi-01",
                        page_id=pid_shared,
                        page_name=f"Brand Multi {tag}",
                        title="Áo khoác gió chống nước",
                        landing_url=f"https://shop-{tag}.brand.com.vn/ao-khoac?fbclid=track1&utm_source=meta",
                    )
                ],
            )
        )
        reg.job_ids.append(res.job_id)

    async with session_maker.begin() as s:
        multi_ad = await s.scalar(
            select(Advertisement).where(
                Advertisement.library_id == f"dm-{tag}-multi-01"
            )
        )
        assert multi_ad is not None
        reg.ad_ids.append(multi_ad.id)
        # Attach verified domain record to multi_ad (updating existing collector row if present).
        existing_dom = await s.scalar(
            select(Domain).where(Domain.hostname == f"shop-{tag}.brand.com.vn")
        )
        if existing_dom is None:
            ver_dom_id = uuid4()
            existing_dom = Domain(
                id=ver_dom_id,
                hostname=f"shop-{tag}.brand.com.vn",
                registrable_domain="brand.com.vn",
                verification_status="verified",
                verification_provider="offline-verifier",
                verification_reference="task08-ref",
                first_seen_at=now,
                last_seen_at=now,
            )
            s.add(existing_dom)
            await s.flush()
        else:
            existing_dom.verification_status = "verified"
            existing_dom.verification_provider = "offline-verifier"
            existing_dom.verification_reference = "task08-ref"
            await s.flush()
        reg.domain_ids.append(existing_dom.id)
        await s.execute(
            pg_insert(advertisement_domains)
            .values(
                advertisement_id=multi_ad.id,
                domain_id=existing_dom.id,
                domain_verification_status="verified",
            )
            .on_conflict_do_nothing(index_elements=["advertisement_id", "domain_id"])
        )

        # Second distinct Fanpage also linking to promo.brand.com.vn + co.uk + unverified domain.
        pid_other = f"dm-fp2-{tag}"
        await _upsert_fanpage(
            s, reg, page_id=pid_other, page_name=f"Other Shop {tag}", observed_at=now
        )
        await _add_ad_with_domain(
            s,
            reg,
            library_id=f"dm-{tag}-02",
            page_id=pid_other,
            title="Giày chạy nam",
            status="inactive",
            start_date=now.date() - timedelta(days=1),
            observed_at=now,
            landing_url=f"https://promo-{tag}.brand.com.vn/giay?utm_campaign=c1",
            domain_links=((f"promo-{tag}.brand.com.vn", "brand.com.vn", "verified"),),
        )
        await _add_ad_with_domain(
            s,
            reg,
            library_id=f"dm-{tag}-uk",
            page_id=pid_other,
            title="London coat",
            status="active",
            start_date=now.date(),
            observed_at=now,
            domain_links=((f"ukshop{tag}.co.uk", f"ukshop{tag}.co.uk", "verified"),),
        )
        await _add_ad_with_domain(
            s,
            reg,
            library_id=f"dm-{tag}-unv",
            page_id=pid_other,
            title="Unverified shop ad",
            status="active",
            start_date=now.date(),
            observed_at=now,
            domain_links=((f"unverified{tag}.com.vn", f"unverified{tag}.com.vn", "unverified"),),
        )

    dom_svc = DomainAnalyzerService(
        settings=make_local_search_settings(),
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
        clock=lambda: now,
    )

    # 1. Domain/subdomain/www/URL with tracking resolves cleanly to verified domain + stripped URLs + multi-provider dedup.
    analysis = await dom_svc.analyze_domain(
        f"https://www.shop-{tag}.brand.com.vn/path?utm_source=fb&fbclid=abc"
    )
    assert analysis.registrable_domain == "brand.com.vn"
    assert analysis.matched_hostname == f"shop-{tag}.brand.com.vn"
    assert set(analysis.observed_hostnames) >= {
        f"shop-{tag}.brand.com.vn",
        f"promo-{tag}.brand.com.vn",
    }
    assert any("ao-khoac" in u and "fbclid" not in u for u in analysis.valid_landing_urls)
    # Multi-provider ad counted ONCE, plus promo ad => 2 ads (NEVER 3!).
    assert analysis.total_observed_ads == 2
    assert analysis.same_owner_inferred is False and analysis.ownership_claim is None
    assert len(analysis.linked_fanpages) == 2

    # 2. .co.uk exact match & fuzzy trigram match & excluded/unverified checks.
    uk_res = await dom_svc.analyze_domain(f"https://www.ukshop{tag}.co.uk/")
    assert uk_res.registrable_domain == f"ukshop{tag}.co.uk"
    fuzzy_page = await dom_svc.search_domains(f"ukshop{tag}", match_mode="fuzzy")
    assert [d.registrable_domain for d in fuzzy_page.items] == [f"ukshop{tag}.co.uk"]

    with pytest.raises(DomainNotFoundError):
        await dom_svc.analyze_domain(f"unverified{tag}.com.vn")
    with pytest.raises(ExcludedDomainError):
        await dom_svc.analyze_domain("https://l.instagram.com/?u=https://evil.vn")

    # 3. Revoke toolzerhub source on uk ad -> disappears completely from DomainAnalyzerService & Fanpage!
    async with session_maker.begin() as s_rev:
        await s_rev.execute(
            text(
                "UPDATE advertisement_sources SET permission_status = 'revoked' "
                "WHERE advertisement_id IN (SELECT id FROM advertisements WHERE library_id = :lib)"
            ),
            {"lib": f"dm-{tag}-uk"},
        )
    with pytest.raises(DomainNotFoundError):
        await dom_svc.analyze_domain(f"ukshop{tag}.co.uk")
    uk_fuzzy_after = await dom_svc.search_domains(f"ukshop{tag}", match_mode="fuzzy")
    assert uk_fuzzy_after.items == []

    # 4. Mixed-source fail-closed: revoking serpapi hides multi_ad even though toolzerhub is allowed.
    async with session_maker.begin() as s_mix:
        await s_mix.execute(
            text(
                "UPDATE advertisement_sources SET permission_status = 'revoked' "
                "WHERE advertisement_id = :ad_id AND provider = 'serpapi'"
            ),
            {"ad_id": multi_ad.id},
        )
    after_mix = await dom_svc.analyze_domain("brand.com.vn")
    assert after_mix.total_observed_ads == 1
    assert [fp.page_id for fp in after_mix.linked_fanpages] == [pid_other]

    fp_svc = FanpageAnalyzerService(
        settings=make_local_search_settings(),
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
        clock=lambda: now,
    )
    with pytest.raises(FanpageNotFoundError):
        await fp_svc.get_fanpage(pid_shared)


@pytest.mark.asyncio
async def test_pg_related_ads_and_local_search_combined_filters(pg_ctx):
    _, session_maker, reg = pg_ctx
    now = datetime(2026, 12, 2, 14, 0, tzinfo=UTC)
    registry = make_policy_registry(make_storable_policy("toolzerhub"))
    tag = uuid4().hex[:6]

    pid_1 = f"rel-fp1-{tag}"
    pid_2 = f"rel-fp2-{tag}"
    shared_sha = "a" * 64
    base_sha_rel = f"{tag}" + "b" * (64 - len(tag))

    async with session_maker.begin() as s:
        await _upsert_fanpage(
            s, reg, page_id=pid_1, page_name=f"Giày Bền {tag}", observed_at=now
        )
        await _upsert_fanpage(
            s, reg, page_id=pid_2, page_name=f"Giày Đẹp {tag}", observed_at=now
        )

        # Anchor ad A1 (on pid_1, verified domain sub1.shoe-{tag}.com.vn, clustered with A3 by SHA-256).
        a1 = await _add_ad_with_domain(
            s,
            reg,
            library_id=f"rel-{tag}-a1",
            page_id=pid_1,
            title="Giày anchor",
            status="active",
            start_date=now.date(),
            observed_at=now,
            media_type="video",
            sha256=base_sha_rel,
            domain_links=((f"sub1.shoe{tag}.com.vn", f"shoe{tag}.com.vn", "verified"),),
        )
        # Sibling on same Fanpage pid_1 (A2), no domain/group overlap.
        a2 = await _add_ad_with_domain(
            s,
            reg,
            library_id=f"rel-{tag}-a2",
            page_id=pid_1,
            title="Dép cùng fanpage",
            status="inactive",
            start_date=now.date() - timedelta(days=3),
            observed_at=now - timedelta(minutes=5),
            sha256=f"{tag}" + "c" * (64 - len(tag)),
        )
        # Related by domain AND creative group (A3 on pid_2).
        a3 = await _add_ad_with_domain(
            s,
            reg,
            library_id=f"rel-{tag}-a3",
            page_id=pid_2,
            title="Giày cùng domain và creative",
            status="active",
            start_date=now.date(),
            observed_at=now - timedelta(minutes=1),
            media_type="video",
            sha256=base_sha_rel,
            domain_links=((f"sub2.shoe{tag}.com.vn", f"shoe{tag}.com.vn", "verified"),),
        )
        # Extra unrelated active ad for domain exact/fuzzy testing.
        a4 = await _add_ad_with_domain(
            s,
            reg,
            library_id=f"rel-{tag}-a4",
            page_id=pid_2,
            title="Giày cùng group thêm",
            status="active",
            start_date=now.date() - timedelta(days=2),
            observed_at=now - timedelta(minutes=2),
            sha256=shared_sha,
        )

    dup_svc = DuplicateDetectionService(
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
        clock=lambda: now,
    )
    await dup_svc.analyze_advertisement_batch(
        advertisement_ids=[a1, a2, a3, a4], batch_size=20
    )

    search_svc = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
        clock=lambda: now,
    )
    rel_svc = RelatedAdsService(
        settings=make_local_search_settings(),
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
        local_search_service=search_svc,
        clock=lambda: now,
    )

    # 1. Related by Fanpage excludes anchor a1 -> returns only a2, supports filters & pagination.
    by_fp = await rel_svc.related_by_fanpage(advertisement_id=a1)
    assert by_fp.relation_reason == "same_fanpage"
    assert [it.ad.library_id for it in by_fp.items] == [f"rel-{tag}-a2"]
    assert by_fp.upstream_attempted is False and by_fp.gateway_requests_made == 0

    # 2. Related by Domain (via advertisement_id) excludes a1 -> finds a3 across subdomains of shoe{tag}.com.vn.
    by_dom = await rel_svc.related_by_domain(advertisement_id=a1)
    assert by_dom.relation_reason == "same_verified_domain"
    assert [it.ad.library_id for it in by_dom.items] == [f"rel-{tag}-a3"]

    # 3. Related by Creative Group excludes a1 -> finds a3.
    by_grp = await rel_svc.related_by_creative_group(advertisement_id=a1)
    assert by_grp.relation_reason == "same_creative_group"
    assert [it.ad.library_id for it in by_grp.items] == [f"rel-{tag}-a3"]

    # 4. Exact subdomain vs root domain vs fuzzy domain vs combined Local Search filters.
    sub1_only = await search_svc.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(
                domain=f"https://sub1.shoe{tag}.com.vn/p?utm_medium=cpc",
                domain_match_mode="exact",
            )
        )
    )
    assert {it.library_id for it in sub1_only.items} == {f"rel-{tag}-a1"}

    root_both = await search_svc.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(
                domain=f"shoe{tag}.com.vn",
                domain_match_mode="exact",
                page_name=f"Giày {tag}",
            )
        )
    )
    assert {it.library_id for it in root_both.items} == {
        f"rel-{tag}-a1",
        f"rel-{tag}-a3",
    }

    combined = await search_svc.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(
                domain=f"shoe{tag}",
                domain_match_mode="fuzzy",
                country="VN",
                media_type="video",
                active_status="active",
                duplicate_count_min=1,
            ),
            sort_by="duplicate_count",
            sort_direction="desc",
            page_size=1,
        )
    )
    assert len(combined.items) == 1 and combined.has_more and combined.next_cursor
    page2 = await search_svc.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(
                domain=f"shoe{tag}",
                domain_match_mode="fuzzy",
                country="VN",
                media_type="video",
                active_status="active",
                duplicate_count_min=1,
            ),
            sort_by="duplicate_count",
            sort_direction="desc",
            page_size=1,
            cursor=combined.next_cursor,
        )
    )
    assert {combined.items[0].library_id, page2.items[0].library_id} == {
        f"rel-{tag}-a1",
        f"rel-{tag}-a3",
    }
    assert page2.has_more is False


@pytest.mark.asyncio
async def test_pg_analytics_benchmark_and_explain_indexes(pg_ctx):
    engine, session_maker, reg = pg_ctx
    now = datetime(2026, 12, 2, 16, 0, tzinfo=UTC)
    registry = make_policy_registry(make_storable_policy("toolzerhub"))
    prefix = f"b8-{uuid4().hex[:5]}-"
    reg.lib_prefixes.append(prefix)

    # Seed 240 ads across 24 Fanpages and 24 verified Domains to measure O(1) SQL counts & index usage.
    fp_ids = [f"{prefix}fp-{k:02d}" for k in range(24)]
    reg.page_ids.extend(fp_ids)
    dom_ids: list[UUID] = []
    async with session_maker.begin() as s:
        await s.execute(
            pg_insert(Fanpage).values(
                [
                    {
                        "id": uuid4(),
                        "platform": "meta",
                        "page_id": pid,
                        "page_name": f"Cửa hàng Benchmark {idx} {prefix}",
                        "page_name_normalized": f"cua hang benchmark {idx} {prefix}",
                        "first_seen_at": now - timedelta(days=5),
                        "last_seen_at": now,
                    }
                    for idx, pid in enumerate(fp_ids)
                ]
            )
        )
        for d_idx in range(24):
            d_id = uuid4()
            dom_ids.append(d_id)
            reg.domain_ids.append(d_id)
            host = f"shop.{prefix}brand{d_idx:02d}.com.vn"
            reg_dom = f"{prefix}brand{d_idx:02d}.com.vn"
            s.add(
                Domain(
                    id=d_id,
                    hostname=host,
                    registrable_domain=reg_dom,
                    verification_status="verified",
                    verification_provider="offline-verifier",
                    verification_reference="bench-ref",
                    first_seen_at=now - timedelta(days=5),
                    last_seen_at=now,
                )
            )
        await s.flush()

        link_rows: list[dict[str, object]] = []
        for i in range(240):
            ad_id = uuid4()
            reg.ad_ids.append(ad_id)
            s.add(
                Advertisement(
                    id=ad_id,
                    platform="meta",
                    library_id=f"{prefix}{i:04d}",
                    page_id=fp_ids[i % 24],
                    title=f"San pham T8 {i}",
                    status="active" if i % 2 == 0 else "inactive",
                    start_date=now.date() - timedelta(days=i % 10),
                    landing_url=f"https://shop.{prefix}brand{i % 24:02d}.com.vn/p/{i}?utm_source=fb",
                    country_code="VN",
                    first_seen_at=now - timedelta(days=3),
                    last_seen_at=now - timedelta(minutes=i),
                )
            )
            s.add(
                AdvertisementSource(
                    id=uuid4(),
                    advertisement_id=ad_id,
                    provider="toolzerhub",
                    operation="search",
                    permission_status="allowed",
                    retention_policy="allowed",
                    first_seen_at=now,
                    last_seen_at=now,
                )
            )
            link_rows.append(
                {
                    "advertisement_id": ad_id,
                    "domain_id": dom_ids[i % 24],
                    "domain_verification_status": "verified",
                }
            )
        await s.flush()
        await s.execute(pg_insert(advertisement_domains).values(link_rows))

    async with session_maker.begin() as s_plan:
        await s_plan.execute(text("ANALYZE fanpages"))
        await s_plan.execute(text("ANALYZE domains"))
        await s_plan.execute(text("ANALYZE advertisements"))
        await s_plan.execute(text("ANALYZE advertisement_domains"))
        await s_plan.execute(text("SET LOCAL enable_seqscan = off"))
        dom_trgm_plan = (
            await s_plan.execute(
                text(
                    "EXPLAIN (ANALYZE, FORMAT TEXT) "
                    "SELECT registrable_domain FROM domains "
                    "WHERE verification_status = 'verified' "
                    "AND registrable_domain LIKE :pat"
                ),
                {"pat": f"%{prefix}brand%"},
            )
        ).scalars().all()
        fp_fts_plan = (
            await s_plan.execute(
                text(
                    "EXPLAIN (ANALYZE, FORMAT TEXT) "
                    "SELECT page_id FROM fanpages "
                    "WHERE to_tsvector('simple'::regconfig, COALESCE(page_name_normalized, '')) "
                    "@@ plainto_tsquery('simple'::regconfig, :q)"
                ),
                {"q": f"cua hang benchmark {prefix}"},
            )
        ).scalars().all()

    assert any("ix_domains_verified_registrable" in line for line in dom_trgm_plan)
    assert any("ix_fanpages_page_name_fts" in line for line in fp_fts_plan)

    fp_svc = FanpageAnalyzerService(
        settings=make_local_search_settings(),
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
        clock=lambda: now,
    )
    dom_svc = DomainAnalyzerService(
        settings=make_local_search_settings(),
        policy_registry=registry,
        session_factory=_make_tx(session_maker),
        clock=lambda: now,
    )

    sql_queries = 0

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        nonlocal sql_queries
        sql_queries += 1

    event.listen(engine.sync_engine, "before_cursor_execute", _count_sql)
    try:
        t0 = time.perf_counter()
        fp_page = await fp_svc.search_fanpages(f"Benchmark {prefix}", page_size=20)
        fp_ms = (time.perf_counter() - t0) * 1000.0
        fp_queries = sql_queries

        sql_queries = 0
        t1 = time.perf_counter()
        dom_page = await dom_svc.search_domains(
            f"{prefix}brand", match_mode="fuzzy", page_size=20
        )
        dom_ms = (time.perf_counter() - t1) * 1000.0
        dom_queries = sql_queries
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _count_sql)

    assert len(fp_page.items) == 20 and fp_page.has_more
    assert len(dom_page.items) == 20 and dom_page.has_more
    assert fp_queries <= 10
    assert dom_queries <= 8
    assert fp_ms < 2500.0 and dom_ms < 2500.0
    print(
        f"BENCHMARK_TASK08_PG17 fp_queries={fp_queries} fp_ms={fp_ms:.2f} "
        f"dom_queries={dom_queries} dom_ms={dom_ms:.2f}"
    )
