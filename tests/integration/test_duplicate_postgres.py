from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import os
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, event, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.app.models import (
    Advertisement,
    AdvertisementSource,
    CollectorJob,
    Creative,
    CreativeGroup,
    CreativeGroupMember,
    Fanpage,
)
from backend.app.repositories import RetentionRepository
from backend.app.services.analytics.duplicate import (
    DuplicateDetectionConfig,
    DuplicateDetectionService,
    DuplicateGroupNotFoundError,
)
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


class _DuplicateTestRegistry:
    def __init__(self) -> None:
        self.ad_ids: list[UUID] = []
        self.lib_prefixes: list[str] = []
        self.group_ids: list[UUID] = []
        self.page_ids: list[str] = []
        self.job_ids: list[UUID] = []


@pytest_asyncio.fixture
async def pg_dup_ctx(allow_loopback_pg):
    url = _validate_local_test_url()
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        connect_args={"command_timeout": 30, "statement_cache_size": 0},
    )
    session_maker = async_sessionmaker(
        engine, expire_on_commit=False, autoflush=False
    )
    reg = _DuplicateTestRegistry()
    try:
        yield engine, session_maker, reg
    finally:
        async with session_maker.begin() as cleanup:
            prefix_ad_ids: list[UUID] = []
            if reg.lib_prefixes:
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
                touched_group_ids = list(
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
                reg.group_ids.extend(touched_group_ids)
                await cleanup.execute(
                    delete(Advertisement).where(Advertisement.id.in_(all_ad_ids))
                )
            if reg.group_ids:
                await cleanup.execute(
                    delete(CreativeGroup).where(
                        CreativeGroup.id.in_(sorted(set(reg.group_ids)))
                    )
                )
            if reg.page_ids:
                await cleanup.execute(
                    delete(Fanpage).where(Fanpage.page_id.in_(sorted(set(reg.page_ids))))
                )
            if reg.job_ids:
                await cleanup.execute(
                    delete(CollectorJob).where(
                        CollectorJob.id.in_(sorted(set(reg.job_ids)))
                    )
                )
        await engine.dispose()


def _make_session_tx(session_maker: async_sessionmaker[AsyncSession]):
    @asynccontextmanager
    async def _tx() -> AsyncIterator[AsyncSession]:
        async with session_maker.begin() as session:
            yield session

    return _tx


def _sha(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _flip_dhash(hex_hash: str, bits: tuple[int, ...]) -> str:
    val = int(hex_hash, 16)
    for b in bits:
        val ^= 1 << b
    return f"{val:016x}"


async def _seed_ad(
    session_maker: async_sessionmaker[AsyncSession],
    reg: _DuplicateTestRegistry,
    *,
    library_id: str,
    platform: str = "meta",
    provider: str = "toolzerhub",
    page_id: str | None = "page-default",
    title: str | None = None,
    body: str | None = None,
    status: str = "active",
    media_type: str = "image",
    sha256: str | None = None,
    perceptual_hash: str | None = None,
    perceptual_hash_algorithm: str | None = None,
    width: int | None = 1080,
    height: int | None = 1080,
    permission_status: str = "allowed",
    retention_policy: str = "allowed",
    retention_expires_at: datetime | None = None,
    observed_at: datetime | None = None,
    include_creative: bool = True,
) -> UUID:
    now = observed_at or datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    ad_id = uuid4()
    reg.ad_ids.append(ad_id)
    async with session_maker.begin() as session:
        if page_id is not None:
            reg.page_ids.append(page_id)
            await session.execute(
                pg_insert(Fanpage)
                .values(
                    id=uuid4(),
                    platform=platform,
                    page_id=page_id,
                    page_name=f"Fanpage {page_id}",
                    first_seen_at=now,
                    last_seen_at=now + timedelta(hours=1),
                )
                .on_conflict_do_nothing(index_elements=["platform", "page_id"])
            )
        session.add(
            Advertisement(
                id=ad_id,
                platform=platform,
                library_id=library_id,
                page_id=page_id,
                title=title,
                body=body,
                status=status,
                first_seen_at=now,
                last_seen_at=now + timedelta(hours=1),
            )
        )
        session.add(
            AdvertisementSource(
                id=uuid4(),
                advertisement_id=ad_id,
                provider=provider,
                operation="search",
                permission_status=permission_status,
                retention_policy=retention_policy,
                retention_expires_at=retention_expires_at,
                first_seen_at=now,
                last_seen_at=now + timedelta(hours=1),
            )
        )
        if include_creative:
            session.add(
                Creative(
                    id=uuid4(),
                    advertisement_id=ad_id,
                    source_provider=provider,
                    media_type=media_type,
                    sha256=sha256,
                    perceptual_hash=perceptual_hash,
                    perceptual_hash_algorithm=perceptual_hash_algorithm,
                    width=width,
                    height=height,
                    first_seen_at=now,
                    last_seen_at=now + timedelta(hours=1),
                )
            )
    return ad_id


@pytest.mark.asyncio
async def test_pg_multiprovider_same_ad_dedup_and_string_library_id(pg_dup_ctx):
    _, session_maker, reg = pg_dup_ctx
    prefix = f"t7id-{uuid4().hex[:6]}-"
    reg.lib_prefixes.append(prefix)
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    registry = make_policy_registry(
        make_storable_policy("toolzerhub"),
        make_storable_policy("serpapi"),
    )
    collector = CollectorService(
        settings=make_collector_settings(),
        policy_registry=registry,
        session_factory=_make_session_tx(session_maker),
    )
    p1_id = f"{prefix}p-1"
    p2_id = f"{prefix}p-2"
    reg.page_ids.extend([p1_id, p2_id])
    res_1 = await collector.ingest_ads(
        IngestAdsRequest(
            provider="toolzerhub",
            response_received_at=now,
            source_observed_at=now,
            ads=[
                make_normalized_ad(
                    provider="toolzerhub",
                    library_id=f"{prefix}00999",
                    page_id=p1_id,
                    title="Dép nam EVA đúc nguyên khối",
                    body="Chất liệu EVA siêu nhẹ chống trượt",
                    description="Bảo hành 6 tháng",
                    media=[
                        {
                            "type": "image",
                            "url": f"https://cdn.example/public/{prefix}-dep.jpg",
                        }
                    ],
                ),
                make_normalized_ad(
                    provider="toolzerhub",
                    library_id=f"{prefix}999",
                    page_id=p2_id,
                    title="Giày chạy bộ nam marathon",
                    body="Đế carbon đàn hồi chuyên nghiệp",
                    description="Size 39 đến 44",
                    media=[
                        {
                            "type": "image",
                            "url": f"https://cdn.example/public/{prefix}-giay.jpg",
                        }
                    ],
                ),
            ],
        )
    )
    reg.job_ids.append(res_1.job_id)
    res_2 = await collector.ingest_ads(
        IngestAdsRequest(
            provider="serpapi",
            response_received_at=now + timedelta(minutes=1),
            source_observed_at=now + timedelta(minutes=1),
            ads=[
                make_normalized_ad(
                    provider="serpapi",
                    library_id=f"{prefix}00999",
                    page_id=p1_id,
                    title="Dép nam EVA đúc nguyên khối",
                    body="Chất liệu EVA siêu nhẹ chống trượt",
                    description="Bảo hành 6 tháng",
                    media=[
                        {
                            "type": "image",
                            "url": f"https://cdn.example/public/{prefix}-dep.jpg",
                        }
                    ],
                )
            ],
        )
    )
    reg.job_ids.append(res_2.job_id)

    async with session_maker() as read_session:
        ad_ids = list(
            (
                await read_session.scalars(
                    select(Advertisement.id)
                    .where(Advertisement.library_id.like(f"{prefix}%"))
                    .order_by(Advertisement.library_id.asc())
                )
            ).all()
        )
        assert len(ad_ids) == 2

    svc = DuplicateDetectionService(
        policy_registry=registry,
        session_factory=_make_session_tx(session_maker),
        clock=lambda: now,
    )
    res = await svc.analyze_advertisement_batch(advertisement_ids=ad_ids, batch_size=20)
    assert res.analyzed_ad_count == 2
    assert res.groups_persisted == 0


@pytest.mark.asyncio
async def test_pg_sha256_phash_bands_clustering_idempotency_merge_split_and_concurrency(
    pg_dup_ctx,
):
    _, session_maker, reg = pg_dup_ctx
    now = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
    registry = make_policy_registry(make_storable_policy("toolzerhub"))

    base_sha = _sha(f"grp-sha-{uuid4().hex}")
    s1 = await _seed_ad(
        session_maker,
        reg,
        library_id=f"sha1-{uuid4().hex[:6]}",
        page_id="pg-1",
        status="active",
        sha256=base_sha,
        observed_at=now,
    )
    s2 = await _seed_ad(
        session_maker,
        reg,
        library_id=f"sha2-{uuid4().hex[:6]}",
        page_id="pg-2",
        status="inactive",
        sha256=base_sha,
        observed_at=now + timedelta(minutes=5),
    )

    base_dhash = "c3a597817e6d5c4b"
    n1 = await _seed_ad(
        session_maker,
        reg,
        library_id=f"nd1-{uuid4().hex[:6]}",
        page_id="pg-3",
        sha256=_sha(f"nd1-{uuid4().hex}"),
        perceptual_hash=base_dhash,
        perceptual_hash_algorithm="dhash64",
        observed_at=now,
    )
    n2 = await _seed_ad(
        session_maker,
        reg,
        library_id=f"nd2-{uuid4().hex[:6]}",
        page_id="pg-4",
        sha256=_sha(f"nd2-{uuid4().hex}"),
        perceptual_hash=_flip_dhash(base_dhash, (2, 18, 35, 51)),
        perceptual_hash_algorithm="vision-image-sha256+dhash64-v1",
        observed_at=now + timedelta(minutes=5),
    )
    insufficient_id = await _seed_ad(
        session_maker,
        reg,
        library_id=f"nofp-{uuid4().hex[:6]}",
        include_creative=False,
        observed_at=now,
    )

    # Confirm phash_bands were automatically populated for n1 and n2.
    async with session_maker() as check_s:
        bands = (
            await check_s.scalars(
                select(Creative.phash_bands).where(
                    Creative.advertisement_id.in_([n1, n2])
                )
            )
        ).all()
        assert all(b is not None and len(b) == 7 for b in bands)

    svc = DuplicateDetectionService(
        policy_registry=registry,
        session_factory=_make_session_tx(session_maker),
        clock=lambda: now,
    )
    first = await svc.analyze_advertisement_batch(
        advertisement_ids=[s1, s2, n1, n2, insufficient_id],
        batch_size=50,
    )
    assert first.groups_persisted == 2
    assert first.insufficient_evidence_ads == 1
    exact_gid = next(
        g.group_id for g in first.groups if g.classification == "EXACT_CREATIVE"
    )
    near_gid = next(
        g.group_id for g in first.groups if g.classification == "NEAR_DUPLICATE_CREATIVE"
    )
    assert exact_gid is not None and near_gid is not None

    # Idempotent re-run preserves exact group UUIDs.
    second = await svc.analyze_advertisement_batch(
        advertisement_ids=[s1, s2, n1, n2, insufficient_id],
        batch_size=50,
    )
    exact_gid_2 = next(
        g.group_id for g in second.groups if g.classification == "EXACT_CREATIVE"
    )
    near_gid_2 = next(
        g.group_id for g in second.groups if g.classification == "NEAR_DUPLICATE_CREATIVE"
    )
    assert exact_gid_2 == exact_gid
    assert near_gid_2 == near_gid

    # Merge scenario: update n2 creative's SHA-256 to base_sha -> joins exact group, prunes near group!
    async with session_maker.begin() as s_edit:
        await s_edit.execute(
            text("UPDATE creatives SET sha256 = :sha WHERE advertisement_id = :ad_id"),
            {"sha": base_sha, "ad_id": n2},
        )
    merged_res = await svc.analyze_advertisement_batch(
        advertisement_ids=[n2],
        batch_size=20,
    )
    assert merged_res.groups_merged >= 1 or merged_res.groups_split_or_removed >= 1
    exact_detail = await svc.get_group(exact_gid)
    # s1, s2, n2 match by SHA-256 (exact=3) and n1 attaches via n2's dHash (similar=1).
    assert exact_detail.statistics.group_ad_count == 4
    assert exact_detail.statistics.exact_creative_count == 3
    assert exact_detail.statistics.similar_creative_count == 1
    with pytest.raises(DuplicateGroupNotFoundError):
        await svc.get_group(near_gid)

    # Split scenario: replace s2's creative SHA-256 with a unique SHA-256 -> drops out of exact group!
    async with session_maker.begin() as s_split:
        await s_split.execute(
            text(
                "UPDATE creatives SET sha256 = :sha, perceptual_hash = NULL, "
                "perceptual_hash_algorithm = NULL, phash_bands = NULL "
                "WHERE advertisement_id = :ad_id"
            ),
            {"sha": _sha(f"split-{uuid4().hex}"), "ad_id": s2},
        )
    split_res = await svc.analyze_advertisement_batch(
        advertisement_ids=[s2],
        batch_size=20,
    )
    assert split_res.unique_ads_marked >= 1
    updated_exact = await svc.get_group(exact_gid)
    assert updated_exact.statistics.group_ad_count == 3

    # Concurrent batch runs serialize safely via advisory lock without deadlock/failure.
    res_a, res_b = await asyncio.gather(
        svc.analyze_advertisement_batch(advertisement_ids=[s1, n2], batch_size=10),
        svc.analyze_advertisement_batch(advertisement_ids=[n1, s2], batch_size=10),
    )
    assert res_a.analyzed_ad_count == 2 and res_b.analyzed_ad_count == 2


@pytest.mark.asyncio
async def test_pg_local_search_duplicate_filter_sort_cursor_policy_and_retention(
    pg_dup_ctx,
):
    _, session_maker, reg = pg_dup_ctx
    now = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)
    registry = make_policy_registry(make_storable_policy("toolzerhub"))

    # Group EX (3 ads -> dup=2, similar=0)
    ex_sha = _sha(f"ls-exact-{uuid4().hex}")
    ex_ids = [
        await _seed_ad(
            session_maker,
            reg,
            library_id=f"ls-ex-{i}-{uuid4().hex[:5]}",
            title=f"Mẫu giày ExactTest {i}",
            sha256=ex_sha,
            observed_at=now + timedelta(minutes=i),
        )
        for i in range(3)
    ]

    # Group ND (4 ads -> dup=3, similar=3)
    nd_hash = "d4e5f6a7b8c9d0e1"
    nd_ids = [
        await _seed_ad(
            session_maker,
            reg,
            library_id=f"ls-nd-{i}-{uuid4().hex[:5]}",
            title=f"Mẫu giày NearDupTest {i}",
            sha256=_sha(f"ls-nd-{i}-{uuid4().hex}"),
            perceptual_hash=_flip_dhash(nd_hash, (i * 5,)) if i > 0 else nd_hash,
            perceptual_hash_algorithm="dhash64",
            observed_at=now + timedelta(minutes=10 + i),
        )
        for i in range(4)
    ]

    # Revocable pair R1 + R2
    rev_sha = _sha(f"ls-rev-{uuid4().hex}")
    r1 = await _seed_ad(
        session_maker,
        reg,
        library_id=f"ls-r1-{uuid4().hex[:5]}",
        title="Mẫu giày SurviveRevoke",
        sha256=rev_sha,
        observed_at=now + timedelta(minutes=30),
    )
    r2 = await _seed_ad(
        session_maker,
        reg,
        library_id=f"ls-r2-{uuid4().hex[:5]}",
        title="Mẫu giày RevokedSibling",
        sha256=rev_sha,
        observed_at=now + timedelta(minutes=31),
    )

    # Unique U (evaluated_unique -> dup=0) & Insufficient N (insufficient_evidence -> dup=None)
    u_id = await _seed_ad(
        session_maker,
        reg,
        library_id=f"ls-u-{uuid4().hex[:5]}",
        title="Mẫu giày UniqueTest",
        sha256=_sha(f"ls-unique-{uuid4().hex}"),
        observed_at=now + timedelta(minutes=40),
    )
    n_id = await _seed_ad(
        session_maker,
        reg,
        library_id=f"ls-n-{uuid4().hex[:5]}",
        title="Mẫu giày NoFpTest",
        include_creative=False,
        observed_at=now + timedelta(minutes=50),
    )

    all_ids = [*ex_ids, *nd_ids, r1, r2, u_id, n_id]
    dup_svc = DuplicateDetectionService(
        policy_registry=registry,
        session_factory=_make_session_tx(session_maker),
        clock=lambda: now,
    )
    batch = await dup_svc.analyze_advertisement_batch(
        advertisement_ids=all_ids, batch_size=50
    )
    nd_group_id = next(
        g.group_id for g in batch.groups if g.classification == "NEAR_DUPLICATE_CREATIVE"
    )
    ex_group_id = next(
        g.group_id
        for g in batch.groups
        if g.classification == "EXACT_CREATIVE" and ex_ids[0] in {m.advertisement_id for m in g.members}
    )
    rev_group_id = next(
        g.group_id
        for g in batch.groups
        if r1 in {m.advertisement_id for m in g.members}
    )
    assert nd_group_id and ex_group_id and rev_group_id

    search_svc = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=registry,
        session_factory=_make_session_tx(session_maker),
        clock=lambda: now,
    )

    # Filter duplicate_count range excludes None (n_id) and 0 (u_id) cleanly.
    f_dup = await search_svc.search(
        LocalSearchQuery(
            keyword="Mẫu giày",
            filters=LocalSearchFilters(duplicate_count_min=2, duplicate_count_max=2),
            sort_by="duplicate_count",
            sort_direction="desc",
        )
    )
    assert len(f_dup.items) == 3
    assert all(ad.duplicate_count == 2 for ad in f_dup.items)
    assert all(ad.creative_group_id == ex_group_id for ad in f_dup.items)
    assert f_dup.data_source == "local"
    assert f_dup.upstream_attempted is False
    assert f_dup.gateway_requests_made == 0

    # Filter similar_creative_count_min=2 returns NearDupTest ads.
    f_sim = await search_svc.search(
        LocalSearchQuery(
            keyword="NearDupTest",
            filters=LocalSearchFilters(similar_creative_count_min=2),
            sort_by="similar_creative_count",
            sort_direction="desc",
        )
    )
    assert len(f_sim.items) == 4
    assert all(ad.similar_creative_count == 3 for ad in f_sim.items)

    # Filter by creative_group_id returns all members of NearDup group.
    f_grp = await search_svc.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(creative_group_id=nd_group_id),
            page_size=10,
        )
    )
    assert len(f_grp.items) == 4

    # Full keyset cursor pagination across duplicate_count desc -> [3,3,3,3,2,2,2,1,1,0,None].
    p1 = await search_svc.search(
        LocalSearchQuery(
            keyword="Mẫu giày",
            sort_by="duplicate_count",
            sort_direction="desc",
            page_size=4,
        )
    )
    assert len(p1.items) == 4 and p1.has_more and p1.next_cursor
    collected = list(p1.items)
    cursor = p1.next_cursor
    while cursor:
        nxt = await search_svc.search(
            LocalSearchQuery(
                keyword="Mẫu giày",
                sort_by="duplicate_count",
                sort_direction="desc",
                page_size=4,
                cursor=cursor,
            )
        )
        collected.extend(nxt.items)
        cursor = nxt.next_cursor
    assert len(collected) == 11
    counts = [ad.duplicate_count for ad in collected]
    assert counts == [3, 3, 3, 3, 2, 2, 2, 1, 1, 0, None]
    # NULL remains NULLS LAST in ASC too.
    asc_page = await search_svc.search(
        LocalSearchQuery(
            keyword="Mẫu giày",
            sort_by="duplicate_count",
            sort_direction="asc",
            page_size=20,
        )
    )
    assert asc_page.items[-1].duplicate_count is None
    assert asc_page.items[0].duplicate_count == 0

    # Revoke r2's source -> SurviveRevoke drops duplicate_count from 1 to 0, group hidden.
    async with session_maker.begin() as s_rev:
        await s_rev.execute(
            text(
                "UPDATE advertisement_sources SET permission_status = 'revoked' "
                "WHERE advertisement_id = :ad_id"
            ),
            {"ad_id": r2},
        )
    after_rev = await search_svc.search(
        LocalSearchQuery(keyword="SurviveRevoke", page_size=5)
    )
    assert len(after_rev.items) == 1
    assert after_rev.items[0].duplicate_count == 0
    assert after_rev.items[0].creative_group_id is None
    with pytest.raises(DuplicateGroupNotFoundError):
        await dup_svc.get_group(rev_group_id)

    # Retention cleanup purges expired ad and cleans up group automatically.
    async with session_maker.begin() as s_ret:
        await s_ret.execute(
            text(
                "UPDATE advertisement_sources SET retention_policy = 'until_expiry', "
                "retention_expires_at = :exp WHERE advertisement_id = :ad_id"
            ),
            {"exp": now - timedelta(days=1), "ad_id": r1},
        )
    async with session_maker.begin() as s_clean:
        cleanup_res = await RetentionRepository(s_clean).execute_batch(
            evaluated_at=now,
            job_completed_before=now - timedelta(days=30),
            batch_size=50,
            dry_run=False,
        )
        assert cleanup_res.ads_deleted >= 2

    async with session_maker() as verify_s:
        rem = await verify_s.scalar(
            select(CreativeGroup).where(CreativeGroup.id == rev_group_id)
        )
        assert rem is None


@pytest.mark.asyncio
async def test_pg_indexed_benchmark_and_explain_plan(pg_dup_ctx):
    engine, session_maker, reg = pg_dup_ctx
    now = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
    registry = make_policy_registry(make_storable_policy("toolzerhub"))

    prefix = f"bench-{uuid4().hex[:5]}-"
    reg.lib_prefixes.append(prefix)

    # Seed 360 diverse ads + 2 clusters (6 target ads + 354 background distractors).
    base_dhash = "9a5c3e1f8d6b4a20"
    ad_ids: list[UUID] = []
    bench_pages = [f"{prefix}pg-{k}" for k in range(20)]
    reg.page_ids.extend(bench_pages)
    async with session_maker.begin() as session:
        await session.execute(
            pg_insert(Fanpage)
            .values(
                [
                    {
                        "id": uuid4(),
                        "platform": "meta",
                        "page_id": pid,
                        "page_name": f"Benchmark Shop {idx}",
                        "first_seen_at": now,
                        "last_seen_at": now + timedelta(hours=1),
                    }
                    for idx, pid in enumerate(bench_pages)
                ]
            )
            .on_conflict_do_nothing(index_elements=["platform", "page_id"])
        )
        for i in range(360):
            ad_id = uuid4()
            ad_ids.append(ad_id)
            reg.ad_ids.append(ad_id)
            if i < 4:
                h_val = _flip_dhash(base_dhash, (i * 3,)) if i > 0 else base_dhash
                sha_val = _sha(f"{prefix}nd-{i}")
            elif i < 8:
                h_val = f"{0x1111222233334444 ^ (i << 7):016x}"
                sha_val = _sha(f"{prefix}shared-exact")
            else:
                h_val = hashlib.sha256(f"{prefix}noise-{i}".encode()).hexdigest()[:16]
                sha_val = _sha(f"{prefix}noise-{i}")

            session.add(
                Advertisement(
                    id=ad_id,
                    platform="meta",
                    library_id=f"{prefix}{i:04d}",
                    page_id=bench_pages[i % 20],
                    title=f"San pham benchmark {i}",
                    status="active",
                    first_seen_at=now,
                    last_seen_at=now + timedelta(seconds=i),
                )
            )
            session.add(
                AdvertisementSource(
                    id=uuid4(),
                    advertisement_id=ad_id,
                    provider="toolzerhub",
                    operation="search",
                    permission_status="allowed",
                    retention_policy="allowed",
                    first_seen_at=now,
                    last_seen_at=now + timedelta(seconds=i),
                )
            )
            session.add(
                Creative(
                    id=uuid4(),
                    advertisement_id=ad_id,
                    source_provider="toolzerhub",
                    media_type="image",
                    sha256=sha_val,
                    perceptual_hash=h_val,
                    perceptual_hash_algorithm="dhash64",
                    width=1000,
                    height=1000,
                    first_seen_at=now,
                    last_seen_at=now + timedelta(seconds=i),
                )
            )

    # Verify PostgreSQL 17 uses GIN ix_creatives_phash_bands and ix_creatives_sha256.
    async with session_maker.begin() as s_ana:
        await s_ana.execute(text("ANALYZE creatives"))
        await s_ana.execute(text("ANALYZE advertisements"))
        await s_ana.execute(text("SET LOCAL enable_seqscan = off"))
        bands_plan = (
            await s_ana.execute(
                text(
                    "EXPLAIN (ANALYZE, FORMAT TEXT) "
                    "SELECT advertisement_id FROM creatives "
                    "WHERE media_type = 'image' "
                    "AND perceptual_hash_algorithm = 'dhash64' "
                    "AND phash_bands IS NOT NULL "
                    "AND phash_bands && ARRAY[100, 200]::integer[]"
                )
            )
        ).scalars().all()
        sha_plan = (
            await s_ana.execute(
                text(
                    "EXPLAIN (ANALYZE, FORMAT TEXT) "
                    "SELECT advertisement_id FROM creatives "
                    "WHERE sha256 = :sha"
                ),
                {"sha": _sha(f"{prefix}shared-exact")},
            )
        ).scalars().all()
    assert any("ix_creatives_phash_bands" in line for line in bands_plan)
    assert any("ix_creatives_sha256" in line for line in sha_plan)

    sql_count = 0

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        nonlocal sql_count
        sql_count += 1

    event.listen(engine.sync_engine, "before_cursor_execute", _count_sql)
    try:
        dup_svc = DuplicateDetectionService(
            policy_registry=registry,
            session_factory=_make_session_tx(session_maker),
            clock=lambda: now,
            default_config=DuplicateDetectionConfig(candidate_limit=100),
        )
        t0 = time.perf_counter()
        res = await dup_svc.analyze_advertisement_batch(
            advertisement_ids=ad_ids[:8], batch_size=20
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _count_sql)

    assert res.groups_persisted == 2
    assert res.candidate_pool_size < 120
    # Strictly bounded candidate comparisons instead of O(N^2) ~ 64,620 across 360 ads.
    assert res.candidate_comparisons < 500
    assert sql_count <= 40
    assert elapsed_ms < 5000.0
    print(
        f"BENCHMARK_PG17 pool_size={res.candidate_pool_size} "
        f"comparisons={res.candidate_comparisons} sql_queries={sql_count} "
        f"elapsed_ms={elapsed_ms:.2f}"
    )
