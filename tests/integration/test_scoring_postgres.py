"""Local PostgreSQL 17 integration tests for TASK 10 Burst Index & Scaling Score."""

from __future__ import annotations

import hashlib
import ipaddress
import os
import socket
import time
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app.models import (
    Advertisement,
    CollectorJob,
    CreativeGroup,
    CreativeGroupSnapshotMember,
    CreativeGroupSnapshotRecord,
    Domain,
    Fanpage,
    FanpageTrackingSnapshot,
)
from backend.app.repositories.ad_search import AdSearchRepository, LocalAdSearchCriteria
from backend.app.services.analytics import (
    AdScoringService,
    DuplicateDetectionService,
    ScoringTargetNotFoundError,
)
from backend.app.services.collector import (
    CollectorService,
    IngestAdsRequest,
    RetentionCleanupRequest,
    RetentionService,
)
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalSearchFilters,
    LocalSearchQuery,
)
from tests.fixtures.collector import (
    make_collector_settings,
    make_denied_policy,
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


class _ScoringCleanup:
    def __init__(self) -> None:
        self.lib_prefixes: list[str] = []
        self.page_ids: list[str] = []
        self.hostnames: list[str] = []
        self.group_keys: list[str] = []
        self.job_ids: list[UUID] = []


@pytest_asyncio.fixture
async def pg_score_ctx(allow_loopback_pg):
    url = _validate_local_test_url()
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"command_timeout": 30, "statement_cache_size": 0},
    )
    session_maker = async_sessionmaker(
        engine, expire_on_commit=False, autoflush=False
    )
    reg = _ScoringCleanup()
    try:
        yield engine, session_maker, reg
    finally:
        async with session_maker.begin() as session:
            for prefix in reg.lib_prefixes:
                ad_ids_subq = select(Advertisement.id).where(
                    Advertisement.library_id.like(f"{prefix}%")
                )
                await session.execute(
                    delete(CreativeGroupSnapshotRecord).where(
                        CreativeGroupSnapshotRecord.id.in_(
                            select(CreativeGroupSnapshotMember.snapshot_id).where(
                                CreativeGroupSnapshotMember.advertisement_id.in_(
                                    ad_ids_subq
                                )
                            )
                        )
                    )
                )
                await session.execute(
                    delete(CreativeGroupSnapshotRecord).where(
                        CreativeGroupSnapshotRecord.representative_advertisement_id.in_(
                            ad_ids_subq
                        )
                    )
                )
                await session.execute(
                    delete(Advertisement).where(
                        Advertisement.library_id.like(f"{prefix}%")
                    )
                )
            if reg.group_keys:
                await session.execute(
                    delete(CreativeGroupSnapshotRecord).where(
                        CreativeGroupSnapshotRecord.group_key.in_(reg.group_keys)
                    )
                )
                await session.execute(
                    delete(CreativeGroup).where(
                        CreativeGroup.group_key.in_(reg.group_keys)
                    )
                )
            if reg.page_ids:
                await session.execute(
                    delete(FanpageTrackingSnapshot).where(
                        FanpageTrackingSnapshot.page_id.in_(reg.page_ids)
                    )
                )
                await session.execute(
                    delete(Fanpage).where(Fanpage.page_id.in_(reg.page_ids))
                )
            if reg.hostnames:
                await session.execute(
                    delete(Domain).where(Domain.hostname.in_(reg.hostnames))
                )
            if reg.job_ids:
                await session.execute(
                    delete(CollectorJob).where(CollectorJob.id.in_(reg.job_ids))
                )
        await engine.dispose()


def _creative_media(sha: str, creative_id: str, phash: str = "ff00aa55cc331188") -> list[dict]:
    return [
        {
            "type": "image",
            "url": f"https://cdn.example.com/{creative_id}.jpg",
            "creative_id": creative_id,
            "sha256": sha,
            "perceptual_hash": phash,
            "perceptual_hash_algorithm": "dhash64",
        }
    ]


@pytest.mark.asyncio
async def test_pg_empty_db_scoring_and_search(pg_score_ctx):
    _, session_maker, _ = pg_score_ctx
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    policy = make_policy_registry(make_storable_policy("toolzerhub"))
    scoring = AdScoringService(
        settings=make_collector_settings(),
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )

    with pytest.raises(ScoringTargetNotFoundError):
        await scoring.score_advertisement(library_id=f"missing-{uuid4().hex}")

    batch = await scoring.score_advertisement_batch(
        advertisement_ids=[uuid4()], limit=10
    )
    assert batch.evaluated_count == 0
    assert batch.persisted_count == 0

    search_svc = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    res = await search_svc.search(
        LocalSearchQuery(
            keyword=f"khongco-{uuid4().hex}",
            filters=LocalSearchFilters(burst_index_min=10.0, scaling_score_min=10.0),
            sort_by="scaling_score",
        )
    )
    assert res.returned_count == 0
    assert res.items == []
    assert res.upstream_attempted is False


@pytest.mark.asyncio
async def test_pg_growing_steady_declining_duplicate_provider_and_scrape_invariance(
    pg_score_ctx,
):
    _, session_maker, reg = pg_score_ctx
    tag = uuid4().hex[:8]
    prefix = f"sc-{tag}-"
    page_grow = f"pg-grow-{tag}"
    page_steady = f"pg-std-{tag}"
    page_decline = f"pg-dec-{tag}"
    domain_grow = f"grow-{tag}.example.com"
    domain_steady = f"steady-{tag}.example.com"
    domain_decline = f"decline-{tag}.example.com"
    reg.lib_prefixes.append(prefix)
    reg.page_ids.extend([page_grow, page_steady, page_decline])
    reg.hostnames.extend([domain_grow, domain_steady, domain_decline])

    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    policy = make_policy_registry(
        make_storable_policy("toolzerhub"),
        make_storable_policy("provider_b"),
    )
    settings = make_collector_settings(collector_batch_size=200)
    collector = CollectorService(
        settings=settings,
        policy_registry=policy,
        session_factory=session_maker.begin,
    )

    sha_grow = hashlib.sha256(f"grow-{tag}".encode()).hexdigest()
    sha_steady = hashlib.sha256(f"steady-{tag}".encode()).hexdigest()
    sha_dec = hashlib.sha256(f"dec-{tag}".encode()).hexdigest()
    ph_grow = "ff00aa55cc331188"
    ph_steady = "00ff55aa33ccaa11"
    ph_dec = "5a5aa5a50f0ff0f0"

    # Baseline days: now-12, now-10, now-8
    for offset in (12, 10, 8):
        ts = now - timedelta(days=offset)
        ads = [
            make_normalized_ad(
                f"{prefix}grow-base-1",
                provider="toolzerhub",
                page_id=page_grow,
                page_name=f"Scale Shop {tag}",
                title="San pham scale hot trend",
                landing_url=f"https://{domain_grow}/p1",
                start_date="2026-11-15",
                is_active=True,
                media=_creative_media(sha_grow, f"cg-{tag}-1", ph_grow),
            ),
            make_normalized_ad(
                f"{prefix}grow-base-2",
                provider="toolzerhub",
                page_id=page_grow,
                page_name=f"Scale Shop {tag}",
                title="San pham scale hot trend",
                landing_url=f"https://{domain_grow}/p2",
                start_date="2026-11-16",
                is_active=True,
                media=_creative_media(sha_grow, f"cg-{tag}-1", ph_grow),
            ),
            make_normalized_ad(
                f"{prefix}steady-1",
                provider="toolzerhub",
                page_id=page_steady,
                page_name=f"Steady Shop {tag}",
                title="San pham on dinh lau nam",
                body=f"Noi dung on dinh rieng {tag}",
                landing_url=f"https://{domain_steady}/s1",
                start_date="2026-06-05",
                is_active=True,
                media=_creative_media(sha_steady, f"cs-{tag}-1", ph_steady),
            ),
            # Duplicate provider observation for steady-1 on same days (must NOT inflate)
            make_normalized_ad(
                f"{prefix}steady-1",
                provider="provider_b",
                page_id=page_steady,
                page_name=f"Steady Shop {tag}",
                title="San pham on dinh lau nam",
                body=f"Noi dung on dinh rieng {tag}",
                landing_url=f"https://{domain_steady}/s1",
                start_date="2026-06-05",
                is_active=True,
                media=_creative_media(sha_steady, f"cs-{tag}-1", ph_steady),
            ),
            make_normalized_ad(
                f"{prefix}dec-1",
                provider="toolzerhub",
                page_id=page_decline,
                page_name=f"Decline Shop {tag}",
                title="San pham dang giam nhiet",
                body=f"Noi dung suy giam {tag}",
                landing_url=f"https://{domain_decline}/d1",
                start_date="2026-11-10",
                is_active=True,
                media=_creative_media(sha_dec, f"cd-{tag}-1", ph_dec),
            ),
            make_normalized_ad(
                f"{prefix}dec-2",
                provider="toolzerhub",
                page_id=page_decline,
                page_name=f"Decline Shop {tag}",
                title="San pham dang giam nhiet 2",
                body=f"Noi dung suy giam 2 {tag}",
                landing_url=f"https://{domain_decline}/d2",
                start_date="2026-11-10",
                is_active=True,
                media=_creative_media(sha_dec, f"cd-{tag}-2", ph_dec),
            ),
        ]
        res = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[a for a in ads if a.provider == "toolzerhub"],
                provider="toolzerhub",
                country_code="VN",
                cache_state="miss",
                response_received_at=ts,
            )
        )
        reg.job_ids.append(res.job_id)
        res_b = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[a for a in ads if a.provider == "provider_b"],
                provider="provider_b",
                country_code="VN",
                cache_state="miss",
                response_received_at=ts,
            )
        )
        reg.job_ids.append(res_b.job_id)

    # Current window days: now-5, now-3, now-1, now (plus repeated scrapes of steady-1)
    for offset in (5, 3, 1, 0):
        ts = now - timedelta(days=offset)
        curr_ads = [
            make_normalized_ad(
                f"{prefix}grow-base-1",
                provider="toolzerhub",
                page_id=page_grow,
                page_name=f"Scale Shop {tag}",
                title="San pham scale hot trend",
                landing_url=f"https://{domain_grow}/p1",
                start_date="2026-11-15",
                is_active=True,
                media=_creative_media(sha_grow, f"cg-{tag}-1", ph_grow),
            ),
            make_normalized_ad(
                f"{prefix}grow-base-2",
                provider="toolzerhub",
                page_id=page_grow,
                page_name=f"Scale Shop {tag}",
                title="San pham scale hot trend",
                landing_url=f"https://{domain_grow}/p2",
                start_date="2026-11-16",
                is_active=True,
                media=_creative_media(sha_grow, f"cg-{tag}-1", ph_grow),
            ),
            make_normalized_ad(
                f"{prefix}grow-new-1",
                provider="toolzerhub",
                page_id=page_grow,
                page_name=f"Scale Shop {tag}",
                title="San pham scale hot trend",
                landing_url=f"https://{domain_grow}/p3",
                start_date="2026-11-28",
                is_active=True,
                media=_creative_media(sha_grow, f"cg-{tag}-1", ph_grow),
            ),
            make_normalized_ad(
                f"{prefix}grow-new-2",
                provider="toolzerhub",
                page_id=page_grow,
                page_name=f"Scale Shop {tag}",
                title="San pham scale hot trend",
                landing_url=f"https://{domain_grow}/p4",
                start_date="2026-11-29",
                is_active=True,
                media=_creative_media(sha_grow, f"cg-{tag}-1", ph_grow),
            ),
            make_normalized_ad(
                f"{prefix}grow-new-3",
                provider="toolzerhub",
                page_id=page_grow,
                page_name=f"Scale Shop {tag}",
                title="San pham scale hot trend",
                landing_url=f"https://{domain_grow}/p5",
                start_date="2026-11-30",
                is_active=True,
                media=_creative_media(sha_grow, f"cg-{tag}-1", ph_grow),
            ),
            make_normalized_ad(
                f"{prefix}steady-1",
                provider="toolzerhub",
                page_id=page_steady,
                page_name=f"Steady Shop {tag}",
                title="San pham on dinh lau nam",
                body=f"Noi dung on dinh rieng {tag}",
                landing_url=f"https://{domain_steady}/s1",
                start_date="2026-06-05",
                is_active=True,
                media=_creative_media(sha_steady, f"cs-{tag}-1", ph_steady),
            ),
            make_normalized_ad(
                f"{prefix}dec-1",
                provider="toolzerhub",
                page_id=page_decline,
                page_name=f"Decline Shop {tag}",
                title="San pham dang giam nhiet",
                body=f"Noi dung suy giam {tag}",
                landing_url=f"https://{domain_decline}/d1",
                start_date="2026-11-10",
                end_date="2026-12-01" if offset == 0 else None,
                is_active=(offset != 0),
                media=_creative_media(sha_dec, f"cd-{tag}-1", ph_dec),
            ),
            make_normalized_ad(
                f"{prefix}dec-2",
                provider="toolzerhub",
                page_id=page_decline,
                page_name=f"Decline Shop {tag}",
                title="San pham dang giam nhiet 2",
                body=f"Noi dung suy giam 2 {tag}",
                landing_url=f"https://{domain_decline}/d2",
                start_date="2026-11-10",
                end_date="2026-11-27",
                is_active=False,
                media=_creative_media(sha_dec, f"cd-{tag}-2", ph_dec),
            ),
        ]
        res = await collector.ingest_ads(
            IngestAdsRequest(
                ads=curr_ads,
                provider="toolzerhub",
                country_code="VN",
                cache_state="miss",
                response_received_at=ts,
            )
        )
        reg.job_ids.append(res.job_id)

    # Mark domains verified and link verified product domain to grow ads cleanly
    async with session_maker.begin() as session:
        await session.execute(
            text(
                "UPDATE domains "
                "SET verification_status = 'verified', "
                "    verification_provider = 'toolzerhub', "
                "    verification_reference = 'test-verified-landing' "
                "WHERE hostname = ANY(:hosts)"
            ),
            {"hosts": [domain_grow, domain_steady, domain_decline]},
        )
        rows = (
            await session.execute(
                select(Advertisement.id, Advertisement.library_id).where(
                    Advertisement.library_id.like(f"{prefix}%")
                )
            )
        ).all()
        id_by_lib = {r.library_id: r.id for r in rows}
        grow_dom_id = await session.scalar(
            select(Domain.id).where(Domain.hostname == domain_grow)
        )
        assert grow_dom_id is not None
        for lib_key, ad_uuid in id_by_lib.items():
            if "grow-" in lib_key:
                await session.execute(
                    text(
                        "INSERT INTO advertisement_domains (advertisement_id, domain_id, domain_verification_status) "
                        "VALUES (:ad_id, :dom_id, 'verified') ON CONFLICT DO NOTHING"
                    ),
                    {"ad_id": ad_uuid, "dom_id": grow_dom_id},
                )

    dup_svc = DuplicateDetectionService(
        settings=settings,
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    dup_res = await dup_svc.analyze_advertisement_batch(
        advertisement_ids=list(id_by_lib.values())
    )
    reg.group_keys.extend(g.group_key for g in dup_res.groups)

    scoring = AdScoringService(
        settings=settings,
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
        duplicate_service=dup_svc,
    )
    grow_res = await scoring.score_advertisement(advertisement_id=id_by_lib[f"{prefix}grow-base-1"])
    steady_res = await scoring.score_advertisement(advertisement_id=id_by_lib[f"{prefix}steady-1"])
    decline_res = await scoring.score_advertisement(advertisement_id=id_by_lib[f"{prefix}dec-1"])

    assert grow_res.scoring_status == "COMPUTED"
    assert steady_res.scoring_status == "COMPUTED"
    assert decline_res.scoring_status == "COMPUTED"

    assert grow_res.burst_index is not None and grow_res.scaling_score is not None
    assert steady_res.burst_index is not None and steady_res.scaling_score is not None
    assert decline_res.burst_index is not None and decline_res.scaling_score is not None

    # Growing > Steady > Declining; steady long-running must NOT score high
    assert grow_res.burst_index > steady_res.burst_index
    assert grow_res.scaling_score > steady_res.scaling_score > decline_res.scaling_score
    assert steady_res.scaling_score < 45.0
    assert grow_res.ready_to_scale_eligible is True
    assert grow_res.weekly_breakout_eligible is True
    assert steady_res.ready_to_scale_eligible is False
    assert decline_res.ready_to_scale_eligible is False

    # Re-ingest steady-1 4 more times on same day -> collection count MUST NOT alter score
    for idx_rep in range(1, 5):
        res_rep = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}steady-1",
                        provider="toolzerhub",
                        page_id=page_steady,
                        page_name=f"Steady Shop {tag}",
                        title="San pham on dinh lau nam",
                        landing_url=f"https://{domain_steady}/s1",
                        start_date="2026-06-05",
                        is_active=True,
                        media=_creative_media(sha_steady, f"cs-{tag}-1"),
                    )
                ],
                provider="toolzerhub",
                country_code="VN",
                cache_state="miss",
                response_received_at=now + timedelta(minutes=idx_rep),
            )
        )
        reg.job_ids.append(res_rep.job_id)

    steady_after = await scoring.score_advertisement(
        advertisement_id=id_by_lib[f"{prefix}steady-1"], as_of=now + timedelta(minutes=10)
    )
    assert steady_after.burst_index == pytest.approx(steady_res.burst_index)
    assert steady_after.scaling_score == pytest.approx(steady_res.scaling_score)

    # Fanpage, Domain & Creative Group entity context helpers work cleanly
    fp_sum = await scoring.score_fanpage_ads(page_id_or_url_or_name=page_grow)
    assert fp_sum.ready_to_scale_count >= 1
    assert fp_sum.max_scaling_score == pytest.approx(grow_res.scaling_score)

    dom_sum = await scoring.score_domain_ads(domain_or_url=domain_grow)
    assert dom_sum.computed_ads_count >= 1

    # TASK 12 growth tabs reuse these persisted scores without rescoring.
    local_search = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    ready = await local_search.search(LocalSearchQuery(discovery_tab="ready_to_scale", page_size=50))
    breakout = await local_search.search(LocalSearchQuery(discovery_tab="weekly_breakout", page_size=50))
    ready_ids = {ad.library_id for ad in ready.items}
    breakout_ids = {ad.library_id for ad in breakout.items}
    assert f"{prefix}grow-base-1" in ready_ids
    assert f"{prefix}grow-base-1" in breakout_ids
    assert f"{prefix}steady-1" not in ready_ids
    assert f"{prefix}dec-1" not in breakout_ids
    assert all(ad.scaling_score is not None for ad in ready.items)
    assert all(ad.burst_index is not None for ad in breakout.items)

    if dup_res.groups:
        grp_sum = await scoring.score_creative_group_ads(group_id=dup_res.groups[0].group_id)
        assert grp_sum.evaluated_ads_count >= 2


@pytest.mark.asyncio
async def test_pg_zero_baseline_stale_incompatible_scope_late_and_future_isolation(
    pg_score_ctx,
):
    _, session_maker, reg = pg_score_ctx
    tag = uuid4().hex[:8]
    prefix = f"edge-{tag}-"
    page_zbase = f"pg-z-{tag}"
    page_scope = f"pg-scp-{tag}"
    page_late = f"pg-late-{tag}"
    reg.lib_prefixes.append(prefix)
    reg.page_ids.extend([page_zbase, page_scope, page_late])

    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    policy = make_policy_registry(make_storable_policy("toolzerhub"))
    settings = make_collector_settings()
    collector = CollectorService(
        settings=settings, policy_registry=policy, session_factory=session_maker.begin
    )

    sha = hashlib.sha256(f"edge-{tag}".encode()).hexdigest()

    # 1. Zero baseline active ads (paused during baseline -> active in current)
    for offset in (11, 9, 8):
        r = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}zb-1",
                        page_id=page_zbase,
                        start_date="2026-11-18",
                        is_active=False,
                        status="paused",
                        media=_creative_media(sha, f"zb-{tag}"),
                    )
                ],
                provider="toolzerhub",
                cache_state="miss",
                response_received_at=now - timedelta(days=offset),
            )
        )
        reg.job_ids.append(r.job_id)

    for offset in (4, 2, 0):
        r = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}zb-1",
                        page_id=page_zbase,
                        start_date="2026-11-18",
                        is_active=True,
                        status="active",
                        media=_creative_media(sha, f"zb-{tag}"),
                    )
                ],
                provider="toolzerhub",
                cache_state="miss",
                response_received_at=now - timedelta(days=offset),
            )
        )
        reg.job_ids.append(r.job_id)

    # 2. Scope mismatch + Late/Future isolation
    for offset in (11, 9):
        r = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}scp-1",
                        page_id=page_scope,
                        start_date="2026-11-18",
                        is_active=True,
                        media=_creative_media(sha, f"scp-{tag}"),
                    )
                ],
                provider="toolzerhub",
                cache_state="miss",
                response_received_at=now - timedelta(days=offset),
            )
        )
        reg.job_ids.append(r.job_id)
    for offset in (3, 1, 0):
        r = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}scp-1",
                        page_id=page_scope,
                        start_date="2026-11-18",
                        is_active=True,
                        media=_creative_media(sha, f"scp-{tag}"),
                    )
                ],
                provider="toolzerhub",
                cache_state="miss",
                response_received_at=now - timedelta(days=offset),
            )
        )
        reg.job_ids.append(r.job_id)

    # Tag current snapshots of scp-1 with an incompatible custom slice scope vs baseline
    async with session_maker.begin() as session:
        rows = (
            await session.execute(
                select(Advertisement.id, Advertisement.library_id).where(
                    Advertisement.library_id.in_([f"{prefix}zb-1", f"{prefix}scp-1"])
                )
            )
        ).all()
        ids = {r.library_id: r.id for r in rows}
        await session.execute(
            text(
                "UPDATE ad_tracking_snapshots SET observed_scope = 'narrow_country_us' "
                "WHERE advertisement_id = :ad_id AND snapshot_date >= :curr_start"
            ),
            {"ad_id": ids[f"{prefix}scp-1"], "curr_start": date(2026, 11, 26)},
        )

    scoring = AdScoringService(
        settings=settings,
        policy_registry=policy,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )

    zb_res = await scoring.score_advertisement(advertisement_id=ids[f"{prefix}zb-1"])
    assert zb_res.scoring_status == "INVALID_BASELINE"
    assert zb_res.burst_index is None
    assert zb_res.scaling_score is None

    scp_res = await scoring.score_advertisement(advertisement_id=ids[f"{prefix}scp-1"])
    assert scp_res.scoring_status == "INCOMPATIBLE_SCOPE"
    assert scp_res.burst_index is None

    # Stale data check when evaluating zb-1 at now + 10 days
    stale_res = await scoring.score_advertisement(
        advertisement_id=ids[f"{prefix}zb-1"],
        as_of=now + timedelta(days=10),
    )
    assert stale_res.scoring_status == "STALE_DATA"
    assert stale_res.burst_index is None

    # Future snapshot isolation & Late arrival handling for page_late
    for offset in (10, 8, 5, 3):
        r = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}late-1",
                        page_id=page_late,
                        start_date="2026-11-18",
                        is_active=True,
                        media=_creative_media(sha, f"lt-{tag}"),
                    )
                ],
                provider="toolzerhub",
                cache_state="miss",
                response_received_at=now - timedelta(days=offset),
            )
        )
        reg.job_ids.append(r.job_id)

    # Future observation on day + 1 must NOT be visible as of `now`
    future_job = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    f"{prefix}late-1",
                    page_id=page_late,
                    start_date="2026-11-18",
                    is_active=True,
                    media=_creative_media(sha, f"lt-{tag}"),
                )
            ],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=now + timedelta(days=1),
        )
    )
    reg.job_ids.append(future_job.job_id)

    async with session_maker.begin() as session:
        late_id = await session.scalar(
            select(Advertisement.id).where(Advertisement.library_id == f"{prefix}late-1")
        )
        assert late_id is not None

    before_late = await scoring.score_advertisement(advertisement_id=late_id, as_of=now)
    # Current has 2 days (now-5, now-3) -> future day+1 excluded, AND now-3 is > 72h?
    # Note now-3 is 72h <= 72h -> insufficient_current_window_coverage (<3 current days)
    assert before_late.scoring_status == "INSUFFICIENT_DATA"

    # Now a late backfill snapshot for day `now` arrives 2 hours later -> recalculation yields COMPUTED
    late_arrived = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    f"{prefix}late-1",
                    page_id=page_late,
                    start_date="2026-11-18",
                    is_active=True,
                    media=_creative_media(sha, f"lt-{tag}"),
                )
            ],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=now - timedelta(hours=1),
        )
    )
    reg.job_ids.append(late_arrived.job_id)
    after_late = await scoring.score_advertisement(advertisement_id=late_id, as_of=now)
    assert after_late.scoring_status == "COMPUTED"
    assert after_late.burst_index is not None


@pytest.mark.asyncio
async def test_pg_revocation_retention_merge_split_and_search_filter_sort_cursor(
    pg_score_ctx,
):
    _, session_maker, reg = pg_score_ctx
    tag = uuid4().hex[:8]
    prefix = f"srch-{tag}-"
    page_a = f"pg-a-{tag}"
    page_b = f"pg-b-{tag}"
    reg.lib_prefixes.append(prefix)
    reg.page_ids.extend([page_a, page_b])

    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    policy_both = make_policy_registry(
        make_storable_policy("toolzerhub"),
        make_storable_policy("provider_rev"),
    )
    settings = make_collector_settings(
        ads_retention_cleanup_enabled=True,
        ads_retention_batch_size=100,
    )
    collector = CollectorService(
        settings=settings, policy_registry=policy_both, session_factory=session_maker.begin
    )
    sha = hashlib.sha256(f"merge-{tag}".encode()).hexdigest()

    # Ingest 4 ads on page_a (toolzerhub) + 1 sibling on provider_rev in creative cluster
    for offset in (10, 8, 4, 2, 0):
        ts = now - timedelta(days=offset)
        r = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}a1",
                        page_id=page_a,
                        title=f"Giay the thao {tag} alpha",
                        start_date="2026-11-18",
                        media=_creative_media(sha, f"c-{tag}"),
                    ),
                    make_normalized_ad(
                        f"{prefix}a2",
                        page_id=page_a,
                        title=f"Giay the thao {tag} beta",
                        start_date="2026-11-28" if offset <= 4 else "2026-11-19",
                        media=_creative_media(sha, f"c-{tag}"),
                    ),
                    make_normalized_ad(
                        f"{prefix}a3",
                        page_id=page_b,
                        title=f"Giay the thao {tag} gamma",
                        body=f"San pham doc lap {tag} gamma",
                        description=f"Mo ta rieng biet {tag}",
                        landing_url=f"https://gamma-{tag}.example.com/p",
                        start_date="2026-11-18",
                        media=_creative_media(
                            hashlib.sha256(f"other-{tag}".encode()).hexdigest(),
                            f"co-{tag}",
                            "00ff00ff00ff00ff",
                        ),
                    ),
                ],
                provider="toolzerhub",
                cache_state="miss",
                response_received_at=ts,
            )
        )
        reg.job_ids.append(r.job_id)

        r_rev = await collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}rev-sib",
                        provider="provider_rev",
                        page_id=page_a,
                        title=f"Giay the thao {tag} revsib",
                        start_date="2026-11-29",
                        media=_creative_media(sha, f"c-{tag}"),
                    )
                ],
                provider="provider_rev",
                cache_state="miss",
                response_received_at=ts,
            )
        )
        reg.job_ids.append(r_rev.job_id)

    async with session_maker.begin() as session:
        rows = (
            await session.execute(
                select(Advertisement.id, Advertisement.library_id).where(
                    Advertisement.library_id.like(f"{prefix}%")
                )
            )
        ).all()
        ids = {r.library_id: r.id for r in rows}

    # Snapshot creative group before merging/splitting
    dup_svc = DuplicateDetectionService(
        settings=settings,
        policy_registry=policy_both,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    dup_res = await dup_svc.analyze_advertisement_batch(
        advertisement_ids=list(ids.values())
    )
    reg.group_keys.extend(g.group_key for g in dup_res.groups)

    scoring = AdScoringService(
        settings=settings,
        policy_registry=policy_both,
        session_factory=session_maker.begin,
        clock=lambda: now,
        duplicate_service=dup_svc,
    )
    batch = await scoring.score_advertisement_batch(
        advertisement_ids=list(ids.values()), persist=True
    )
    assert batch.computed_count >= 3

    # Verify in-memory revocation of `provider_rev` immediately hides any score referencing it!
    policy_only_th = make_policy_registry(
        make_storable_policy("toolzerhub"),
        make_denied_policy("provider_rev"),
    )
    scoring_revoked = AdScoringService(
        settings=settings,
        policy_registry=policy_only_th,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    with pytest.raises(ScoringTargetNotFoundError):
        await scoring_revoked.get_persisted_advertisement_score(
            advertisement_id=ids[f"{prefix}rev-sib"]
        )
    # Sibling a1 whose cluster included `provider_rev` also fail-closes stored score
    with pytest.raises(ScoringTargetNotFoundError):
        await scoring_revoked.get_persisted_advertisement_score(
            advertisement_id=ids[f"{prefix}a1"]
        )

    # Local-first Search with policy_only_th excludes revoked scores from burst filter,
    # while still allowing `a3` (whose provider & context used only toolzerhub) to sort cleanly!
    search_svc = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=policy_only_th,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    page1 = await search_svc.search(
        LocalSearchQuery(
            keyword=f"Giay the thao {tag}",
            sort_by="scaling_score",
            sort_direction="desc",
            page_size=2,
        )
    )
    assert page1.returned_count == 2
    assert page1.has_more is True
    assert page1.next_cursor is not None
    # Sorted descending with NULLS LAST: `a3` (computed) first, `a1`/`a2` (score hidden due to revoked sib) last
    assert page1.items[0].library_id == f"{prefix}a3"
    assert page1.items[0].scaling_score is not None

    page2 = await search_svc.search(
        LocalSearchQuery(
            keyword=f"Giay the thao {tag}",
            sort_by="scaling_score",
            sort_direction="desc",
            page_size=2,
            cursor=page1.next_cursor,
        )
    )
    seen_libs = [i.library_id for i in page1.items] + [i.library_id for i in page2.items]
    assert len(seen_libs) == len(set(seen_libs)) == 3
    assert f"{prefix}rev-sib" not in seen_libs

    filtered = await search_svc.search(
        LocalSearchQuery(
            keyword=f"Giay the thao {tag}",
            filters=LocalSearchFilters(scaling_score_min=10.0),
            sort_by="burst_index",
            sort_direction="desc",
        )
    )
    assert [i.library_id for i in filtered.items] == [f"{prefix}a3"]

    # Retention cleanup invalidates revoked/mixed scores cleanly
    ret = RetentionService(
        settings=settings,
        policy_registry=policy_only_th,
        session_factory=session_maker.begin,
        clock=lambda: now,
    )
    report = await ret.run_cleanup(
        RetentionCleanupRequest(dry_run=False, enforce_registry_revocations=True)
    )
    assert report.scores_invalidated >= 1


@pytest.mark.asyncio
async def test_pg_scoring_benchmark_and_explain_indexes(pg_score_ctx):
    engine, session_maker, reg = pg_score_ctx
    tag = uuid4().hex[:8]
    prefix = f"bmk10-{tag}-"
    page_prefix = f"pg10-{tag}-"
    reg.lib_prefixes.append(prefix)

    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    policy = make_policy_registry(make_storable_policy("toolzerhub"))
    settings = make_collector_settings(collector_batch_size=200)
    collector = CollectorService(
        settings=settings, policy_registry=policy, session_factory=session_maker.begin
    )

    num_ads = 100
    num_pages = 10
    for p in range(num_pages):
        reg.page_ids.append(f"{page_prefix}{p:02d}")

    sha = hashlib.sha256(f"bmk10-{tag}".encode()).hexdigest()
    for offset in (10, 8, 4, 2, 0):
        ts = now - timedelta(days=offset)
        ads = [
            make_normalized_ad(
                f"{prefix}{idx:03d}",
                page_id=f"{page_prefix}{idx % num_pages:02d}",
                page_name=f"Bench Page {idx % num_pages}",
                title=f"Bench Product {tag} {idx}",
                start_date="2026-11-28" if (idx % 2 == 0 and offset <= 4) else "2026-11-18",
                media=_creative_media(sha if idx < 20 else hashlib.sha256(f"{idx}".encode()).hexdigest(), f"cb-{tag}-{idx}"),
            )
            for idx in range(num_ads)
        ]
        job_res = await collector.ingest_ads(
            IngestAdsRequest(
                ads=ads,
                provider="toolzerhub",
                country_code="VN",
                cache_state="miss",
                response_received_at=ts,
            )
        )
        reg.job_ids.append(job_res.job_id)

    async with session_maker.begin() as session:
        ad_ids = list(
            (
                await session.scalars(
                    select(Advertisement.id)
                    .where(Advertisement.library_id.like(f"{prefix}%"))
                    .order_by(Advertisement.library_id.asc())
                )
            ).all()
        )
    assert len(ad_ids) == num_ads

    scoring = AdScoringService(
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
        t0 = time.perf_counter()
        batch_res = await scoring.score_advertisement_batch(
            advertisement_ids=ad_ids, limit=100, persist=True
        )
        batch_ms = (time.perf_counter() - t0) * 1000
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count_queries)

    assert batch_res.evaluated_count == num_ads
    assert batch_res.computed_count == num_ads
    assert batch_res.persisted_count == num_ads
    # Strictly bounded O(1) queries independent of batch size 100
    assert sql_count <= 10
    assert batch_ms < 2500

    async with engine.connect() as raw_conn:
        autocommit_conn = await raw_conn.execution_options(isolation_level="AUTOCOMMIT")
        await autocommit_conn.execute(text("VACUUM ANALYZE advertisement_scores"))

    async with session_maker() as session:
        repo = AdSearchRepository(session)
        stmt = repo._build_search_statement(
            LocalAdSearchCriteria(
                permitted_providers=frozenset({"toolzerhub"}),
                evaluated_at=now,
                burst_index_min=1.0,
                sort_by="burst_index",
                sort_direction="desc",
                page_size=20,
            )
        )
        compiled = stmt.compile(
            dialect=engine.dialect, compile_kwargs={"literal_binds": True}
        )
        plan = "\n".join(
            (
                await session.execute(text(f"EXPLAIN (ANALYZE, BUFFERS) {compiled}"))
            ).scalars().all()
        )
        assert "ix_advertisement_scores_" in plan or "advertisement_scores" in plan

    print(
        f"\nBENCHMARK_TASK10_PG17 batch_ads={num_ads} batch_queries={sql_count} "
        f"batch_ms={batch_ms:.2f}"
    )
