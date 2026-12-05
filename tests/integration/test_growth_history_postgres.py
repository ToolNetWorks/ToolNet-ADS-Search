"""Local PostgreSQL 17 integration tests for TASK 09 tracking & growth history."""

from __future__ import annotations

import asyncio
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
from sqlalchemy import delete, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.app.models import (
    AdTrackingSnapshot,
    Advertisement,
    AdvertisementObservation,
    CollectorJob,
    CreativeGroup,
    CreativeGroupSnapshotMember,
    CreativeGroupSnapshotRecord,
    Domain,
    Fanpage,
    FanpageTrackingSnapshot,
)
from backend.app.services.analytics import (
    AdGrowthHistoryService,
    DuplicateDetectionService,
    HistoryTargetNotFoundError,
)
from backend.app.services.collector import (
    CollectorService,
    IngestAdsRequest,
    RetentionCleanupRequest,
    RetentionService,
)
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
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


class _HistoryCleanup:
    def __init__(self) -> None:
        self.lib_prefixes: list[str] = []
        self.page_ids: list[str] = []
        self.hostnames: list[str] = []
        self.group_keys: list[str] = []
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
    reg = _HistoryCleanup()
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


@asynccontextmanager
async def _count_sql(engine) -> AsyncIterator[list[str]]:
    statements: list[str] = []

    def _listener(conn, cursor, statement, parameters, context, executemany):
        del conn, cursor, parameters, context, executemany
        if not statement.strip().upper().startswith(("BEGIN", "COMMIT", "ROLLBACK")):
            statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _listener)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _listener)


def _registry(*providers: str):
    return make_policy_registry(*(make_storable_policy(p) for p in providers))


@pytest.mark.asyncio
async def test_pg_tracking_dates_reconfirmation_idempotency_cache_and_late_snapshots(
    pg_ctx,
):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    lib = f"t9track-{suffix}"
    page_id = f"p9-{suffix}"
    reg.lib_prefixes.append(lib)
    reg.page_ids.append(page_id)

    registry = _registry("toolzerhub", "rapidapi")
    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=registry,
        session_factory=session_maker.begin,
    )

    # Day 2 (2026-11-28 10:00Z): ingested first, yet source start_date is earlier (2026-11-20).
    t_day2_a = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
    t_day2_b = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
    r1 = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib,
                    page_id=page_id,
                    page_name="Track Page",
                    start_date="2026-11-20",
                    end_date=None,
                    is_active=True,
                    landing_url=None,
                    followers=1200,
                )
            ],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=t_day2_a,
        )
    )
    reg.job_ids.append(r1.job_id)

    # Re-confirm identical payload on the SAME day at t_day2_b -> must merge, not duplicate!
    r1_confirm = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib,
                    page_id=page_id,
                    page_name="Track Page",
                    start_date="2026-11-20",
                    end_date=None,
                    is_active=True,
                    landing_url=None,
                    followers=1200,
                )
            ],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=t_day2_b,
        )
    )
    reg.job_ids.append(r1_confirm.job_id)

    # Replay exact t_day2_a timestamp -> must stay 100% idempotent (confirmation_count stays 2).
    r1_replay = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib,
                    page_id=page_id,
                    page_name="Track Page",
                    start_date="2026-11-20",
                    end_date=None,
                    is_active=True,
                    landing_url=None,
                    followers=1200,
                )
            ],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=t_day2_a,
        )
    )
    reg.job_ids.append(r1_replay.job_id)

    # Cache hit on Nov 29 & stale response on Nov 30 must NEVER write tracking snapshots!
    r_hit = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib,
                    page_id=page_id,
                    start_date="2026-11-20",
                    is_active=True,
                    landing_url=None,
                )
            ],
            provider="toolzerhub",
            cache_state="hit",
            response_received_at=datetime(2026, 11, 29, 10, 0, tzinfo=UTC),
        )
    )
    r_stale = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib,
                    page_id=page_id,
                    start_date="2026-11-20",
                    is_active=True,
                    landing_url=None,
                )
            ],
            provider="toolzerhub",
            cache_state="stale",
            source_observed_at=datetime(2026, 11, 27, 8, 0, tzinfo=UTC),
            response_received_at=datetime(2026, 11, 30, 10, 0, tzinfo=UTC),
        )
    )
    reg.job_ids.extend([r_hit.job_id, r_stale.job_id])

    # Late out-of-order snapshot arriving later for Day 0 (2026-11-25).
    r_late = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    lib,
                    provider="rapidapi",
                    page_id=page_id,
                    start_date="2026-11-20",
                    is_active=True,
                    landing_url=None,
                )
            ],
            provider="rapidapi",
            cache_state="miss",
            response_received_at=datetime(2026, 11, 25, 9, 0, tzinfo=UTC),
        )
    )
    reg.job_ids.append(r_late.job_id)

    # Later batch on Dec 01 collects ANOTHER ad (ad disappears from scan) -> must NOT mark stopped!
    other_lib = f"{lib}-other"
    r_other = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    other_lib,
                    page_id=page_id,
                    start_date="2026-12-01",
                    is_active=True,
                    landing_url=None,
                )
            ],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        )
    )
    reg.job_ids.append(r_other.job_id)

    async with session_maker() as session:
        ad_row = await session.scalar(
            select(Advertisement).where(Advertisement.library_id == lib)
        )
        assert ad_row is not None
        assert ad_row.first_seen_at == t_day2_a
        assert ad_row.last_seen_at == t_day2_b
        assert ad_row.status == "active"

        snap_rows = (
            await session.scalars(
                select(AdTrackingSnapshot)
                .where(AdTrackingSnapshot.advertisement_id == ad_row.id)
                .order_by(AdTrackingSnapshot.observed_at.asc())
            )
        ).all()
        # Exactly 2 tracking snapshots: Nov 25 (late) and Nov 28 (confirmation_count == 2).
        assert len(snap_rows) == 2
        assert [s.snapshot_date for s in snap_rows] == [
            date(2026, 11, 25),
            date(2026, 11, 28),
        ]
        nov28 = snap_rows[1]
        assert nov28.observed_at == t_day2_a
        assert nov28.last_confirmed_at == t_day2_b
        assert nov28.confirmation_count == 2

    svc = AdGrowthHistoryService(
        policy_registry=registry,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )
    hist = await svc.get_advertisement_history(
        library_id=lib,
        window="custom",
        start_date=date(2026, 11, 25),
        end_date=date(2026, 12, 2),
    )
    assert hist.start_date == date(2026, 11, 20)
    assert hist.first_seen_at == t_day2_a
    assert hist.earliest_verified_observed_at == datetime(2026, 11, 25, 9, 0, tzinfo=UTC)
    assert hist.latest_confirmed_at == t_day2_b
    assert hist.current_status == "active"
    # Calendar span: 2026-11-20..2026-12-02 = 13 days. Status is stale (last confirmed Nov 28, clock Dec 2).
    # running_days is None because ACTIVE status is not verified fresh; calendar_span_days reflects schedule.
    assert hist.duration.running_days is None
    assert hist.duration.calendar_span_days == 13
    assert hist.duration.confirmed_active_days == 2
    assert hist.duration.is_continuous_verified is False
    # Nov 29 (cache hit), Nov 30 (stale), Dec 01 (omitted from scan), Dec 02 all reported missing.
    assert date(2026, 11, 29) in hist.missing_observation_dates
    assert date(2026, 11, 30) in hist.missing_observation_dates
    assert date(2026, 12, 1) in hist.missing_observation_dates
    assert hist.data_coverage.interpolated is False

    # Keyset cursor pagination roundtrip over snapshots (page_size=1).
    p1 = await svc.get_advertisement_history(
        library_id=lib,
        window="custom",
        start_date=date(2026, 11, 25),
        end_date=date(2026, 12, 2),
        page_size=1,
    )
    assert p1.returned_snapshot_count == 1
    assert p1.has_more_snapshots is True
    assert p1.next_snapshot_cursor is not None
    p2 = await svc.get_advertisement_history(
        library_id=lib,
        window="custom",
        start_date=date(2026, 11, 25),
        end_date=date(2026, 12, 2),
        page_size=1,
        cursor=p1.next_snapshot_cursor,
    )
    assert p2.returned_snapshot_count == 1
    assert p2.has_more_snapshots is False
    assert {p1.snapshots[0].snapshot_id, p2.snapshots[0].snapshot_id} == {
        s.id for s in snap_rows
    }


@pytest.mark.asyncio
async def test_pg_creative_group_merge_split_preserves_history_and_concurrent_ingest(
    pg_ctx,
):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    prefix = f"t9cg-{suffix}-"
    page_id = f"pg9cg-{suffix}"
    host = f"verify-{suffix}.brand.com.vn"
    reg.lib_prefixes.append(prefix)
    reg.page_ids.append(page_id)
    reg.hostnames.append(host)

    registry = _registry("toolzerhub", "rapidapi")
    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=registry,
        session_factory=session_maker.begin,
    )

    # Pre-verify domain so verified-domain snapshots record cleanly.
    async with session_maker.begin() as session:
        session.add(
            Domain(
                hostname=host,
                registrable_domain="brand.com.vn",
                verification_status="verified",
                verification_provider="offline-verifier",
                verification_reference="v-t9",
                first_seen_at=datetime(2026, 11, 20, tzinfo=UTC),
                last_seen_at=datetime(2026, 11, 20, tzinfo=UTC),
            )
        )

    sha_shared = "1" * 64
    sha_split = "2" * 64

    # Day 1 (2026-11-25): Ad A and Ad B share sha_shared; also test concurrent multi-provider write.
    day1 = datetime(2026, 11, 25, 10, 0, tzinfo=UTC)
    res_conc = await asyncio.gather(
        collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}a",
                        provider="toolzerhub",
                        page_id=page_id,
                        page_name="Cluster Shop",
                        start_date="2026-11-25",
                        landing_url=f"https://{host}/a",
                        media=[
                            {
                                "type": "image",
                                "url": "https://cdn.example/a.jpg",
                                "sha256": sha_shared,
                            }
                        ],
                    )
                ],
                provider="toolzerhub",
                cache_state="miss",
                response_received_at=day1,
            )
        ),
        collector.ingest_ads(
            IngestAdsRequest(
                ads=[
                    make_normalized_ad(
                        f"{prefix}b",
                        provider="rapidapi",
                        page_id=page_id,
                        page_name="Cluster Shop",
                        start_date="2026-11-25",
                        landing_url=f"https://{host}/b",
                        media=[
                            {
                                "type": "image",
                                "url": "https://cdn.example/b.jpg",
                                "sha256": sha_shared,
                            }
                        ],
                    )
                ],
                provider="rapidapi",
                cache_state="miss",
                response_received_at=day1,
            )
        ),
    )
    reg.job_ids.extend([r.job_id for r in res_conc])

    async with session_maker() as session:
        ad_rows = (
            await session.scalars(
                select(Advertisement)
                .where(Advertisement.library_id.in_([f"{prefix}a", f"{prefix}b"]))
                .order_by(Advertisement.library_id)
            )
        ).all()
        ad_a_id, ad_b_id = ad_rows[0].id, ad_rows[1].id

    dup_day1 = DuplicateDetectionService(
        policy_registry=registry,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 11, 25, 12, 0, tzinfo=UTC),
    )
    batch1 = await dup_day1.analyze_advertisement_batch(
        advertisement_ids=[ad_a_id, ad_b_id]
    )
    assert len(batch1.groups) == 1
    g1_id = batch1.groups[0].group_id
    g1_key = batch1.groups[0].group_key
    assert g1_id is not None
    reg.group_keys.append(g1_key)

    # Day 5 (2026-11-29): Split/merge by ingesting Ad C + Ad D with sha_split, and updating Ad B
    # to sha_split while marking Ad A inactive — triggering group recomputation & split!
    day5 = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
    r_day5 = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    f"{prefix}c",
                    provider="toolzerhub",
                    page_id=page_id,
                    start_date="2026-11-29",
                    landing_url=f"https://{host}/c",
                    media=[
                        {
                            "type": "image",
                            "url": "https://cdn.example/c.jpg",
                            "sha256": sha_split,
                        }
                    ],
                ),
                make_normalized_ad(
                    f"{prefix}d",
                    provider="toolzerhub",
                    page_id=page_id,
                    start_date="2026-11-29",
                    end_date="2026-11-29",
                    is_active=False,
                    landing_url=f"https://{host}/d",
                    media=[
                        {
                            "type": "image",
                            "url": "https://cdn.example/d.jpg",
                            "sha256": sha_split,
                        }
                    ],
                ),
            ],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=day5,
        )
    )
    reg.job_ids.append(r_day5.job_id)

    # Split Ad B into sha_split group so G1 drops below 2 members and gets deleted from live creative_groups!
    async with session_maker.begin() as session:
        ad_b = await session.scalar(
            select(Advertisement).where(Advertisement.id == ad_b_id)
        )
        assert ad_b is not None
        from backend.app.models import Creative

        cr_b = await session.scalar(
            select(Creative).where(Creative.advertisement_id == ad_b_id)
        )
        assert cr_b is not None
        cr_b.sha256 = sha_split

    async with session_maker() as session:
        all_ads = (
            await session.scalars(
                select(Advertisement).where(Advertisement.library_id.like(f"{prefix}%"))
            )
        ).all()
        all_ids = [a.id for a in all_ads]

    dup_day5 = DuplicateDetectionService(
        policy_registry=registry,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
    )
    batch5 = await dup_day5.analyze_advertisement_batch(advertisement_ids=all_ids)
    assert len(batch5.groups) == 1
    g2_key = batch5.groups[0].group_key
    reg.group_keys.append(g2_key)
    assert batch5.groups[0].statistics.group_ad_count == 3  # Ad B, C, D merged!

    # Live CreativeGroup G1 (g1_key) no longer exists in live creative_groups (split/mutated),
    # yet Day 1 history MUST STILL preserve G1 (2 ads) via both group_key and group_id!
    svc = AdGrowthHistoryService(
        policy_registry=registry,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )
    g1_by_key = await svc.get_creative_group_history(group_key=g1_key, window="30d")
    assert g1_by_key.group_key == g1_key
    assert g1_by_key.summary.observed_ads == 2
    assert [p.snapshot_date for p in g1_by_key.daily_timeline] == [date(2026, 11, 25)]
    assert g1_by_key.daily_timeline[0].observed_ads == 2

    g1_by_id = await svc.get_creative_group_history(group_id=g1_id, window="30d")
    # Reconciler reused g1_id on merge; Day 1 snapshot stays 2 ads while Day 5 shows 3!
    assert [p.snapshot_date for p in g1_by_id.daily_timeline] == [
        date(2026, 11, 25),
        date(2026, 11, 29),
    ]
    assert g1_by_id.daily_timeline[0].observed_ads == 2
    assert g1_by_id.daily_timeline[1].observed_ads == 3

    # Advertisement Ad B history: Day 1 shows G1 (member_count=2), whereas Day 5 Ad C shows G2 (3).
    ad_b_hist = await svc.get_advertisement_history(advertisement_id=ad_b_id, window="30d")
    assert ad_b_hist.snapshots[0].creative_group_id == g1_id
    assert ad_b_hist.snapshots[0].creative_group_member_count == 2

    # Zero-baseline Fanpage growth & positive/negative growth over 5d/7d/14d/30d windows:
    fp_hist = await svc.get_fanpage_history(page_id=page_id, window="7d")
    # Current 7d (Nov 26..Dec 02) has 2 ads (c active, d stopped) on Nov 29; baseline 7d (Nov 19..Nov 25) had 2 active ads (a, b).
    assert fp_hist.summary.observed_ads == 2
    assert fp_hist.summary.active_ads == 1
    assert fp_hist.summary.stopped_ads == 1
    assert fp_hist.period_comparison.comparison_status == "computed"
    assert fp_hist.period_comparison.observed_ads.absolute_change == 0
    assert fp_hist.period_comparison.observed_ads.percentage_change == 0.0
    assert fp_hist.period_comparison.active_ads.absolute_change == -1
    assert fp_hist.period_comparison.active_ads.percentage_change == -50.0
    assert fp_hist.period_comparison.stopped_ads.baseline == 0
    assert fp_hist.period_comparison.stopped_ads.current == 1
    assert fp_hist.period_comparison.stopped_ads.absolute_change == 1
    assert fp_hist.period_comparison.stopped_ads.percentage_change is None

    fp_5d = await svc.get_fanpage_history(page_id=page_id, window="5d")
    assert fp_5d.window_preset == "5d"
    assert fp_5d.summary.observed_ads == 2

    # Domain history shows 0 baseline -> insufficient_data, percentage_change=None when earlier 14d/30d empty.
    dom_14 = await svc.get_domain_history(
        domain_or_url=f"https://{host}/item?utm_source=meta", window="14d"
    )
    assert dom_14.registrable_domain == "brand.com.vn"
    assert dom_14.summary.observed_ads == 4
    assert dom_14.period_comparison.comparison_status == "insufficient_data"
    assert dom_14.period_comparison.observed_ads.percentage_change is None
    dom_30 = await svc.get_domain_history(domain_or_url=host, window="30d")
    assert dom_30.window_preset == "30d"
    assert dom_30.summary.observed_ads == 4


@pytest.mark.asyncio
async def test_pg_source_revocation_retention_cleanup_and_empty_db(pg_ctx):
    _, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:10]
    prefix = f"t9rev-{suffix}-"
    page_id = f"pg9rev-{suffix}"
    host = f"rev-{suffix}.example.vn"
    reg.lib_prefixes.append(prefix)
    reg.page_ids.append(page_id)
    reg.hostnames.append(host)

    async with session_maker.begin() as session:
        session.add(
            Domain(
                hostname=host,
                registrable_domain="example.vn",
                verification_status="verified",
                verification_provider="offline-verifier",
                verification_reference="v-rev",
                first_seen_at=datetime(2026, 11, 20, tzinfo=UTC),
                last_seen_at=datetime(2026, 11, 20, tzinfo=UTC),
            )
        )

    full_reg = _registry("toolzerhub", "rapidapi")
    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=full_reg,
        session_factory=session_maker.begin,
    )
    day1 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    r_a = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    f"{prefix}good",
                    provider="toolzerhub",
                    page_id=page_id,
                    page_name="Revoke Check",
                    start_date="2026-12-01",
                    landing_url=f"https://{host}/good",
                    followers=500,
                )
            ],
            provider="toolzerhub",
            cache_state="miss",
            response_received_at=day1,
        )
    )
    r_b = await collector.ingest_ads(
        IngestAdsRequest(
            ads=[
                make_normalized_ad(
                    f"{prefix}bad",
                    provider="rapidapi",
                    page_id=page_id,
                    page_name="Revoke Check",
                    start_date="2026-12-01",
                    landing_url=f"https://{host}/bad",
                    followers=999,
                )
            ],
            provider="rapidapi",
            cache_state="miss",
            response_received_at=day1,
        )
    )
    reg.job_ids.extend([r_a.job_id, r_b.job_id])

    # Before revocation: both toolzerhub and rapidapi ads visible -> 2 ads, followers=[500, 999].
    svc_full = AdGrowthHistoryService(
        policy_registry=full_reg,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )
    fp_full = await svc_full.get_fanpage_history(page_id=page_id, window="5d")
    assert fp_full.summary.observed_ads == 2
    assert {m.provider for m in fp_full.metadata_snapshots} == {"toolzerhub", "rapidapi"}

    # Revoke rapidapi in policy WITHOUT deleting DB rows yet: must fail closed with zero leak!
    revoked_reg = make_policy_registry(
        make_storable_policy("toolzerhub"),
        make_storable_policy("rapidapi").model_copy(
            update={"storage_right": "denied"}
        ),
    )
    svc_rev = AdGrowthHistoryService(
        policy_registry=revoked_reg,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )
    fp_rev = await svc_rev.get_fanpage_history(page_id=page_id, window="5d")
    assert fp_rev.summary.observed_ads == 1
    assert {m.provider for m in fp_rev.metadata_snapshots} == {"toolzerhub"}
    dom_rev = await svc_rev.get_domain_history(domain_or_url=host, window="5d")
    assert dom_rev.summary.observed_ads == 1
    with pytest.raises(HistoryTargetNotFoundError):
        await svc_rev.get_advertisement_history(library_id=f"{prefix}bad")

    # Run RetentionService with enforce_registry_revocations=True to purge rapidapi snapshots & ads!
    ret_settings = make_collector_settings(
        ads_retention_cleanup_enabled=True, ads_retention_batch_size=100
    )
    ret_svc = RetentionService(
        settings=ret_settings,
        policy_registry=revoked_reg,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )
    dry_report = await ret_svc.run_cleanup(
        RetentionCleanupRequest(dry_run=True, enforce_registry_revocations=True)
    )
    assert dry_report.ads_deleted >= 1

    exec_report = await ret_svc.run_cleanup(
        RetentionCleanupRequest(dry_run=False, enforce_registry_revocations=True)
    )
    assert exec_report.ads_deleted >= 1
    assert exec_report.snapshots_deleted >= 1  # FanpageTrackingSnapshot for rapidapi purged!

    async with session_maker() as session:
        rem_bad_fp = await session.scalar(
            select(func.count(FanpageTrackingSnapshot.id)).where(
                FanpageTrackingSnapshot.page_id == page_id,
                FanpageTrackingSnapshot.provider == "rapidapi",
            )
        )
        assert rem_bad_fp == 0
        rem_bad_obs = await session.scalar(
            select(func.count(AdvertisementObservation.id)).where(
                AdvertisementObservation.provider == "rapidapi",
                AdvertisementObservation.advertisement_id.in_(
                    select(Advertisement.id).where(
                        Advertisement.library_id == f"{prefix}bad"
                    )
                ),
            )
        )
        assert rem_bad_obs == 0

    # Empty DB / nonexistent targets fail cleanly with 0 fake data.
    empty_svc = AdGrowthHistoryService(
        policy_registry=full_reg,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )
    with pytest.raises(HistoryTargetNotFoundError):
        await empty_svc.get_fanpage_history(page_id=f"missing-{suffix}")
    empty_ov = await empty_svc.get_growth_overview(platform="tiktok", window="7d")
    assert empty_ov.summary.observed_ads == 0
    assert empty_ov.daily_timeline == []


@pytest.mark.asyncio
async def test_pg_history_benchmark_and_explain_indexes(pg_ctx):
    engine, session_maker, reg = pg_ctx
    suffix = uuid4().hex[:8]
    prefix = f"t9bench-{suffix}-"
    host = f"bench-{suffix}.shop.vn"
    reg.lib_prefixes.append(prefix)
    reg.hostnames.append(host)
    page_ids = [f"pb9-{suffix}-{i}" for i in range(6)]
    reg.page_ids.extend(page_ids)

    async with session_maker.begin() as session:
        session.add(
            Domain(
                hostname=host,
                registrable_domain="shop.vn",
                verification_status="verified",
                verification_provider="offline-verifier",
                verification_reference="v-bench",
                first_seen_at=datetime(2026, 11, 20, tzinfo=UTC),
                last_seen_at=datetime(2026, 11, 20, tzinfo=UTC),
            )
        )

    registry = _registry("toolzerhub")
    collector = CollectorService(
        settings=make_collector_settings(collector_batch_size=200),
        policy_registry=registry,
        session_factory=session_maker.begin,
    )
    # Seed 120 ads x 3 days = 360 verified snapshot rows across 6 Fanpages & 1 verified domain.
    base_bench_ts = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)
    for day_offset in (0, 2, 4):
        obs_ts = base_bench_ts + timedelta(days=day_offset)
        ads_batch = [
            make_normalized_ad(
                f"{prefix}{idx:03d}",
                page_id=page_ids[idx % len(page_ids)],
                page_name=f"Bench Page {idx % len(page_ids)}",
                start_date="2026-11-26" if idx % 2 == 0 else "2026-11-29",
                is_active=(idx % 4 != 0) or day_offset == 0,
                end_date="2026-11-30" if idx % 4 == 0 and day_offset == 4 else None,
                landing_url=f"https://{host}/p/{idx}",
            )
            for idx in range(120)
        ]
        res = await collector.ingest_ads(
            IngestAdsRequest(
                ads=ads_batch,
                provider="toolzerhub",
                cache_state="miss",
                response_received_at=obs_ts,
                batch_size=120,
            )
        )
        reg.job_ids.append(res.job_id)

    svc = AdGrowthHistoryService(
        policy_registry=registry,
        session_factory=session_maker.begin,
        clock=lambda: datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
    )

    async with _count_sql(engine) as ad_queries:
        t0 = time.perf_counter()
        ad_hist = await svc.get_advertisement_history(
            library_id=f"{prefix}001", window="30d"
        )
        ad_ms = (time.perf_counter() - t0) * 1000.0

    async with _count_sql(engine) as fp_queries:
        t1 = time.perf_counter()
        fp_hist = await svc.get_fanpage_history(page_id=page_ids[0], window="7d")
        fp_ms = (time.perf_counter() - t1) * 1000.0

    async with _count_sql(engine) as dom_queries:
        t2 = time.perf_counter()
        dom_hist = await svc.get_domain_history(domain_or_url=host, window="7d")
        dom_ms = (time.perf_counter() - t2) * 1000.0

    async with _count_sql(engine) as ov_queries:
        t3 = time.perf_counter()
        ov_hist = await svc.get_growth_overview(window="7d")
        ov_ms = (time.perf_counter() - t3) * 1000.0

    assert ad_hist.returned_snapshot_count == 3
    assert fp_hist.summary.observed_ads == 20
    assert dom_hist.summary.observed_ads == 120
    assert ov_hist.summary.observed_ads >= 120
    assert len(ad_queries) <= 10
    assert len(fp_queries) <= 14
    assert len(dom_queries) <= 14
    assert len(ov_queries) <= 12

    # Verify PostgreSQL planner uses index scans for ad & fanpage time-range queries.
    async with session_maker() as session:
        await session.execute(text("SET enable_seqscan = off"))
        plan_ad = "\n".join(
            (
                await session.scalars(
                    text(
                        "EXPLAIN (ANALYZE, FORMAT TEXT) "
                        "SELECT id FROM ad_tracking_snapshots "
                        "WHERE advertisement_id = :ad_id "
                        "AND snapshot_date BETWEEN DATE '2026-11-25' AND DATE '2026-12-02' "
                        "ORDER BY observed_at DESC"
                    ),
                    {"ad_id": ad_hist.advertisement_id},
                )
            ).all()
        )
        plan_fp = "\n".join(
            (
                await session.scalars(
                    text(
                        "EXPLAIN (ANALYZE, FORMAT TEXT) "
                        "SELECT id FROM ad_tracking_snapshots "
                        "WHERE platform = 'meta' AND page_id = :pid "
                        "AND snapshot_date BETWEEN DATE '2026-11-25' AND DATE '2026-12-02'"
                    ),
                    {"pid": page_ids[0]},
                )
            ).all()
        )
    assert (
        "ix_ad_tracking_snapshots_ad_date" in plan_ad
        or "ix_ad_tracking_snapshots_ad_observed_at" in plan_ad
    )
    assert "ix_ad_tracking_snapshots_page_date" in plan_fp

    print(
        f"BENCHMARK_TASK09_PG17 ad_queries={len(ad_queries)} ad_ms={ad_ms:.2f} "
        f"fp_queries={len(fp_queries)} fp_ms={fp_ms:.2f} "
        f"dom_queries={len(dom_queries)} dom_ms={dom_ms:.2f} "
        f"ov_queries={len(ov_queries)} ov_ms={ov_ms:.2f}"
    )
