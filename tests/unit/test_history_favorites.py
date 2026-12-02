"""Offline unit tests for Search History & Favorites (TASK 14)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings
from backend.app.providers.gateway.client import GatewayClient
from backend.app.schemas.ads import AdMedia
from backend.app.schemas.analytics import (
    AdAnalytics,
    AnalyticsMetric,
    EstimatedMetrics,
    ScenarioValues,
)
from backend.app.schemas.history_favorites import (
    UserActivityEntitlementSpec,
    UserWorkspaceContext,
)
from backend.app.schemas.media_download import (
    MediaDownloadActorContext,
    MediaDownloadEntitlementSpec,
)
from backend.app.schemas.search import SearchQuery
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.campaign import CampaignBuilderService, CampaignPlanInput
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.history_favorites import (
    FavoriteCollectionConflictError,
    FavoriteCollectionCreate,
    FavoriteCollectionNotFoundError,
    FavoriteCollectionUpdate,
    FavoriteEntitlementError,
    FavoriteInvalidInputError,
    FavoriteNotFoundError,
    FavoritesQuery,
    FavoritesService,
    HistoryEntitlementError,
    HistoryEntryNotFoundError,
    HistoryInvalidQueryError,
    RecordSearchHistoryInput,
    SavedAdSourceUnavailableError,
    SaveFavoriteInput,
    SearchHistoryQuery,
    SearchHistoryService,
)
from backend.app.services.media import _runtime as media_runtime
from backend.app.services.media.downloads import (
    AdMediaDownloadService,
    CdnHostGrant,
    InMemoryMediaDownloadLedger,
    MediaDownloadRequest,
)
from backend.app.services.media.sources.downloader import VideoDownloadService
from backend.app.services.search.local_schemas import (
    CoverageAssessment,
    FreshnessAssessment,
    LocalFirstSearchResponse,
    LocalSearchAd,
)
from backend.app.services.vision.client import OpenAICompatibleVisionClient
from tests.fixtures.estimation import make_metric_benchmark
from tests.fixtures.local_search import make_local_search_ad

FIXED_NOW = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def forbid_live_ai_gateway_and_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("TASK 14 offline tests must never call AI, Gateway, FFmpeg, or proxy")

    monkeypatch.setattr(media_runtime, "run_process", forbidden)
    monkeypatch.setattr(VideoDownloadService, "download", forbidden)
    monkeypatch.setattr(OpenAICompatibleVisionClient, "analyze", forbidden)
    monkeypatch.setattr(OpenAICompatibleVisionClient, "analyze_frames", forbidden)
    monkeypatch.setattr(GatewayClient, "search_ads", forbidden)


class _MutableClock:
    def __init__(self, current: datetime = FIXED_NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


def _actor(
    *,
    tenant_id=None,
    user_id=None,
    **entitlement_overrides: object,
) -> UserWorkspaceContext:
    return UserWorkspaceContext(
        tenant_id=tenant_id or uuid4(),
        user_id=user_id or uuid4(),
        entitlements=UserActivityEntitlementSpec(**entitlement_overrides),  # type: ignore[arg-type]
    )


def _download_actor(tenant_id, user_id) -> MediaDownloadActorContext:
    return MediaDownloadActorContext(
        tenant_id=tenant_id,
        user_id=user_id,
        entitlements=MediaDownloadEntitlementSpec(daily_download_request_limit=25),
    )


def _storable_policy(provider: str = "toolzerhub", **overrides: object) -> SourceStoragePolicy:
    values: dict[str, object] = {
        "provider": provider,
        "storage_right": "storable",
        "retention_policy": "until_expiry",
        "retention_period_days": 30,
        "permission_status": "verified",
        "permission_reference": f"perm-{provider}",
        "allow_creative_urls": True,
        "allowed_countries": frozenset({"VN"}),
    }
    values.update(overrides)
    return SourceStoragePolicy(**values)  # type: ignore[arg-type]


def _cdn_grant(provider: str = "toolzerhub") -> CdnHostGrant:
    return CdnHostGrant(
        provider=provider,
        allowed_media_hosts=frozenset({"video.cdn.test", "img.cdn.test"}),
        allows_media_download=True,
        supports_direct_cdn_download=True,
        supports_http_302_redirect=True,
        supports_url_refresh=False,
        contract_reference="contract-ref",
        permission_reference="perm-ref",
    )


def _rich_local_ad(
    library_id: str,
    *,
    provider: str = "toolzerhub",
    platform: str = "meta",
    title: str = "Đèn ngủ thông minh",
    burst_index: float | None = 68.5,
    scaling_score: float | None = 74.0,
    estimated_spend_min: Decimal | None = Decimal(150),
    running_days: int | None = 12,
    creative_media_types: list[str] | None = None,
    publisher_platforms: list[str] | None = None,
    start_date: date | None = date(2026, 11, 20),
    media_assets: list[AdMedia] | None = None,
) -> LocalSearchAd:
    base = make_local_search_ad(
        library_id=library_id,
        provider=provider,
        platform=platform,
        title=title,
        publisher_platforms=publisher_platforms or ["facebook", "instagram"],
        start_date=start_date,
        running_days=running_days,
        verified_domains=["shopgiadung.com.vn"],
    )
    base_spend = estimated_spend_min or Decimal(150)
    metric = AnalyticsMetric(
        status="AVAILABLE",
        classification="TOOLNET_ESTIMATED",
        reason_codes=(),
        value=base_spend,
        lower_bound=Decimal(100),
        upper_bound=Decimal(220),
        scenarios=ScenarioValues(low=Decimal(100), base=base_spend, high=Decimal(220)),
        unit="currency",
        currency="USD",
        evidence_references=("fixture:spend",),
        methodology="Offline synthetic spend estimation fixture.",
    )
    analytics = AdAnalytics(
        estimated_metrics=EstimatedMetrics(estimated_total_spend=metric),
        data_quality="AVAILABLE",
    )
    default_media = [
        AdMedia.model_validate(
            {
                "type": "video",
                "url": "https://video.cdn.test/sd.mp4",
                "thumbnail_url": "https://img.cdn.test/thumb.jpg",
                "video_hd_url": "https://video.cdn.test/hd_original.mp4",
            }
        ),
        AdMedia.model_validate(
            {
                "type": "image",
                "url": "https://img.cdn.test/full.png",
            }
        ),
    ]
    return base.model_copy(
        update={
            "media": media_assets if media_assets is not None else default_media,
            "creative_media_types": creative_media_types or ["video", "image"],
            "analytics": analytics,
            "burst_index": burst_index,
            "scaling_score": scaling_score,
            "estimated_spend_min": estimated_spend_min,
            "estimated_spend_max": Decimal(220) if estimated_spend_min is not None else None,
            "estimated_reach_min": Decimal(4000),
            "estimated_reach_max": Decimal(6000),
            "duplicate_count": 3,
        }
    )


def _benchmarks() -> BenchmarkRegistry:
    entries = []
    for media_type in ("image", "video", "mixed"):
        entries.extend(
            [
                make_metric_benchmark(
                    kind="cpm",
                    media_type=media_type,
                    lower_bound=Decimal(2),
                    base_value=Decimal(3),
                    upper_bound=Decimal(5),
                ),
                make_metric_benchmark(
                    kind="frequency",
                    media_type=media_type,
                    currency=None,
                    lower_bound=Decimal(2),
                    base_value=Decimal(3),
                    upper_bound=Decimal(4),
                ),
                make_metric_benchmark(
                    kind="ctr",
                    media_type=media_type,
                    currency=None,
                    lower_bound=Decimal(1),
                    base_value=Decimal(2),
                    upper_bound=Decimal(3),
                    rate_unit="percent",
                ),
            ]
        )
    return BenchmarkRegistry(tuple(entries))


def _favorites_service(
    catalog: dict[tuple[str, str], LocalSearchAd],
    *,
    policy_registry: SourcePolicyRegistry | None = None,
    retention: dict[tuple[str, str], datetime] | None = None,
    clock: _MutableClock | None = None,
) -> FavoritesService:
    policies = policy_registry or SourcePolicyRegistry(
        {"toolzerhub": _storable_policy("toolzerhub")}
    )
    active_clock = clock or _MutableClock()
    dl_service = AdMediaDownloadService(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        policy_registry=policies,
        cdn_grants={"toolzerhub": _cdn_grant("toolzerhub")},
        ledger=InMemoryMediaDownloadLedger(),
        clock=active_clock,
    )
    builder = CampaignBuilderService(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        policy_registry=policies,
        benchmarks=_benchmarks(),
        clock=active_clock,
    )
    return FavoritesService(
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        policy_registry=policies,
        ad_catalog=catalog,
        catalog_retention_expires_at=retention,
        campaign_builder_service=builder,
        media_download_service=dl_service,
        benchmarks=_benchmarks(),
        clock=active_clock,
    )


# -------------------- Search History Tests --------------------


@pytest.mark.asyncio
async def test_search_history_records_all_search_types_and_isolates_owners() -> None:
    clock = _MutableClock()
    service = SearchHistoryService(clock=clock)
    tenant_a = uuid4()
    owner_a = _actor(tenant_id=tenant_a)
    other_user_same_tenant = _actor(tenant_id=tenant_a)
    other_tenant = _actor()

    kw_item = await service.record_search(
        owner_a,
        RecordSearchHistoryInput(
            search_type="keyword",
            status="completed",
            returned_count=12,
            keyword="Đèn ngủ cảm ứng",
            country="vn",
            mode="product",
            publisher_platforms=("facebook", "instagram"),
            selected_filters={"media_type": "video", "country": "VN"},
            replay_query=SearchQuery(keyword="Đèn ngủ cảm ứng", country="VN", mode="product"),
        ),
    )
    clock.advance(minutes=1)
    img_item = await service.record_search(
        owner_a,
        RecordSearchHistoryInput(
            search_type="image",
            status="completed",
            returned_count=5,
            image_sha256="a" * 64,
            publisher_platforms=("facebook",),
            selected_filters={"aspect_ratio": "1:1"},
        ),
    )
    clock.advance(minutes=1)
    vid_item = await service.record_search(
        owner_a,
        RecordSearchHistoryInput(
            search_type="video",
            status="empty",
            returned_count=0,
            video_sha256="b" * 64,
            publisher_platforms=("instagram",),
        ),
    )
    clock.advance(minutes=1)
    url_item = await service.record_search(
        owner_a,
        RecordSearchHistoryInput(
            search_type="url_reels",
            status="completed",
            returned_count=8,
            source_platform="Instagram",
            source_video_id="DR123ABC",
            source_url="https://www.instagram.com/reel/DR123ABC/?igsh=share#frag",
            publisher_platforms=("instagram",),
        ),
    )
    assert url_item.normalized_source_url == "https://www.instagram.com/reel/DR123ABC/"
    assert url_item.source_platform == "instagram"
    assert kw_item.has_replay_query is True
    assert img_item.image_sha256 == "a" * 64
    assert vid_item.status == "empty"

    # Cross-user and cross-tenant isolation
    with pytest.raises(HistoryEntryNotFoundError):
        await service.get_entry(other_user_same_tenant, kw_item.history_id)
    with pytest.raises(HistoryEntryNotFoundError):
        await service.get_entry(other_tenant, kw_item.history_id)
    assert await service.delete_entry(other_user_same_tenant, kw_item.history_id) is False

    # Search within history (Vietnamese fold + zero AI/API guarantees)
    page = await service.list_history(
        owner_a,
        SearchHistoryQuery(keyword="den ngu cam ung"),
    )
    assert page.api_requests_made == 0
    assert page.ai_requests_made == 0
    assert [item.history_id for item in page.items] == [kw_item.history_id]

    reels_page = await service.list_history(
        owner_a,
        SearchHistoryQuery(search_type="url_reels", publisher_platform="instagram"),
    )
    assert [item.history_id for item in reels_page.items] == [url_item.history_id]

    # Keyset pagination across all 4 items
    p1 = await service.list_history(owner_a, SearchHistoryQuery(page_size=2))
    assert p1.returned_count == 2
    assert p1.has_more is True
    assert p1.next_cursor is not None
    p2 = await service.list_history(
        owner_a, SearchHistoryQuery(page_size=2, cursor=p1.next_cursor)
    )
    assert p2.returned_count == 2
    assert p2.has_more is False
    assert [i.history_id for i in (*p1.items, *p2.items)] == [
        url_item.history_id,
        vid_item.history_id,
        img_item.history_id,
        kw_item.history_id,
    ]

    # Delete one and clear remainder
    assert await service.delete_entry(owner_a, img_item.history_id) is True
    assert await service.delete_entry(owner_a, img_item.history_id) is False
    cleared = await service.clear_history(owner_a)
    assert cleared == 3
    empty_page = await service.list_history(owner_a)
    assert empty_page.returned_count == 0


@pytest.mark.asyncio
async def test_search_history_rejects_raw_media_secrets_and_cross_filter_cursors() -> None:
    service = SearchHistoryService()
    owner = _actor()

    invalid_inputs = [
        RecordSearchHistoryInput(
            search_type="image",
            selected_filters={"raw_bytes": "abcd"},
        ),
        RecordSearchHistoryInput(
            search_type="image",
            selected_filters={"payload": b"\x89PNG\r\n"},
        ),
        RecordSearchHistoryInput(
            search_type="image",
            selected_filters={"image": "data:image/png;base64,iVBORw0KGgo="},
        ),
        RecordSearchHistoryInput(
            search_type="keyword",
            selected_filters={"nested": {"access_token": "secret"}},
        ),
        RecordSearchHistoryInput(
            search_type="url_reels",
            source_url="https://user:pass@instagram.com/reel/abc",
        ),
        RecordSearchHistoryInput(
            search_type="url_reels",
            source_url="https://instagram.com/reel/abc?access_token=secret",
        ),
        RecordSearchHistoryInput(
            search_type="url_reels",
            source_url="data:video/mp4;base64,AAAA",
        ),
    ]
    for bad in invalid_inputs:
        with pytest.raises(HistoryInvalidQueryError):
            await service.record_search(owner, bad)

    # Cursor fingerprint tampering guard
    clock = _MutableClock()
    paged_service = SearchHistoryService(clock=clock)
    for idx in range(3):
        clock.advance(seconds=idx + 1)
        await paged_service.record_search(
            owner,
            RecordSearchHistoryInput(search_type="keyword", keyword=f"test {idx}"),
        )
    p1 = await paged_service.list_history(owner, SearchHistoryQuery(page_size=2))
    assert p1.next_cursor is not None
    with pytest.raises(HistoryInvalidQueryError):
        await paged_service.list_history(
            owner,
            SearchHistoryQuery(search_type="keyword", cursor=p1.next_cursor),
        )


@pytest.mark.asyncio
async def test_search_history_rerun_retention_and_entitlements() -> None:
    clock = _MutableClock()
    service = SearchHistoryService(clock=clock)
    owner = _actor(history_retention_days=7, max_history_entries=2)

    entry = await service.record_search(
        owner,
        RecordSearchHistoryInput(
            search_type="keyword",
            keyword="Áo khoác gió",
            replay_query=SearchQuery(keyword="Áo khoác gió", country="VN", mode="keyword"),
        ),
    )

    mock_response = LocalFirstSearchResponse(
        items=[],
        returned_count=0,
        has_more=False,
        search_mode="local_only",
        data_source="local",
        freshness_status="empty",
        coverage_status="empty",
        upstream_attempted=False,
        upstream_status="not_needed",
        partial_result=False,
        query_fingerprint="0" * 64,
        freshness=FreshnessAssessment(
            status="empty",
            freshness_threshold_seconds=86400,
            note="empty",
        ),
        coverage=CoverageAssessment(
            status="empty",
            returned_count=0,
            has_more=False,
            min_results_threshold=10,
            effective_min_results=10,
            scope_description="VN",
        ),
    )
    local_search = AsyncMock()
    local_search.search = AsyncMock(return_value=mock_response)

    rerun = await service.rerun_entry(
        owner, entry.history_id, local_search_service=local_search
    )
    assert rerun.search_source == "local_search"
    assert rerun.ai_requests_made == 0
    local_search.search.assert_awaited_once()

    # Entitlement enforcement: max_history_entries=2
    await service.record_search(
        owner, RecordSearchHistoryInput(search_type="keyword", keyword="second")
    )
    with pytest.raises(HistoryEntitlementError):
        await service.record_search(
            owner, RecordSearchHistoryInput(search_type="keyword", keyword="third")
        )

    blocked = _actor(
        can_use_search_history=False,
        can_rerun_history_queries=False,
    )
    with pytest.raises(HistoryEntitlementError):
        await service.record_search(
            blocked, RecordSearchHistoryInput(search_type="keyword", keyword="no")
        )
    with pytest.raises(HistoryEntitlementError):
        await service.rerun_entry(
            _actor(can_rerun_history_queries=False),
            entry.history_id,
            local_search_service=local_search,
        )

    # Retention expiration
    clock.advance(days=8)
    with pytest.raises(HistoryEntryNotFoundError):
        await service.get_entry(owner, entry.history_id)
    assert (await service.list_history(owner)).returned_count == 0
    assert await service.purge_expired() == 2


# -------------------- Favorites, Collections & Intelligence Tests --------------------


@pytest.mark.asyncio
async def test_favorites_collections_deduplication_notes_and_isolation() -> None:
    ad1 = _rich_local_ad("AD-100", title="Bình giữ nhiệt Lock&Lock")
    ad2 = _rich_local_ad("AD-200", title="Máy xay mini cầm tay")
    catalog = {("meta", "AD-100"): ad1, ("meta", "AD-200"): ad2}
    clock = _MutableClock()
    service = _favorites_service(catalog, clock=clock)

    owner_a = _actor(max_collections=2, max_saved_favorites=3)
    owner_b = _actor()

    col_prod = await service.create_collection(
        owner_a, FavoriteCollectionCreate(name="Gia dụng WIN", kind="product")
    )
    # Conflict on accent/case-folded duplicate name
    with pytest.raises(FavoriteCollectionConflictError):
        await service.create_collection(
            owner_a, FavoriteCollectionCreate(name="gia dung win", kind="custom")
        )
    await service.create_collection(
        owner_a, FavoriteCollectionCreate(name="Ngành nhà bếp", kind="category")
    )
    # Quota limit max_collections=2
    with pytest.raises(FavoriteEntitlementError):
        await service.create_collection(
            owner_a, FavoriteCollectionCreate(name="Bộ sưu tập 3", kind="custom")
        )

    # Multi-platform ad saved twice with same (platform, library_id) is strictly deduplicated
    res1 = await service.save_favorite(
        owner_a,
        SaveFavoriteInput(
            platform="meta",
            library_id="AD-100",
            collection_ids=(col_prod.collection_id,),
            note="Scale tốt ở miền Bắc",
        ),
    )
    assert res1.created is True
    assert set(res1.item.ad.platforms) == {"facebook", "instagram"}  # type: ignore[union-attr]

    res2 = await service.save_favorite(
        owner_a,
        SaveFavoriteInput(platform="META", library_id=" AD-100 "),
    )
    assert res2.created is False
    assert res2.item.favorite_id == res1.item.favorite_id
    assert res2.item.note == "Scale tốt ở miền Bắc"

    # Cross-owner isolation: User B cannot assign User A's collection or read User A's favorite
    with pytest.raises(FavoriteCollectionNotFoundError):
        await service.save_favorite(
            owner_b,
            SaveFavoriteInput(
                platform="meta",
                library_id="AD-100",
                collection_ids=(col_prod.collection_id,),
            ),
        )
    with pytest.raises(FavoriteNotFoundError):
        await service.get_saved_ad_detail(owner_b, res1.item.favorite_id)

    # User B saves same Library ID cleanly in their own workspace
    b_res = await service.save_favorite(
        owner_b, SaveFavoriteInput(platform="meta", library_id="AD-100")
    )
    assert b_res.created is True
    assert b_res.item.favorite_id != res1.item.favorite_id

    # Update note + rename collection
    updated = await service.update_note(owner_a, res1.item.favorite_id, "Ghi chú mới")
    assert updated.note == "Ghi chú mới"
    renamed = await service.update_collection(
        owner_a, col_prod.collection_id, FavoriteCollectionUpdate(name="Gia dụng Top")
    )
    assert renamed.name == "Gia dụng Top"
    assert renamed.item_count == 1

    # Deleting collection unlinks membership cleanly without deleting the saved favorite
    assert await service.delete_collection(owner_a, col_prod.collection_id) is True
    detail = await service.get_saved_ad_detail(owner_a, res1.item.favorite_id)
    assert detail.collection_ids == ()
    assert await service.remove_by_identity(owner_a, platform="meta", library_id="AD-100") is True
    with pytest.raises(FavoriteNotFoundError):
        await service.get_saved_ad_detail(owner_a, res1.item.favorite_id)


@pytest.mark.asyncio
async def test_favorites_sort_nulls_last_keyset_pagination_and_filtering() -> None:
    clock = _MutableClock()
    ad1 = _rich_local_ad("AD-1", burst_index=90.0, scaling_score=85.0, start_date=date(2026, 11, 25))
    ad2 = _rich_local_ad("AD-2", burst_index=55.0, scaling_score=60.0, start_date=date(2026, 11, 18))
    ad3 = _rich_local_ad("AD-3", burst_index=None, scaling_score=None, start_date=None)
    ad4 = _rich_local_ad(
        "AD-4",
        title="Balo laptop chống nước",
        burst_index=72.0,
        creative_media_types=["image"],
        publisher_platforms=["facebook"],
        media_assets=[
            AdMedia.model_validate({"type": "image", "url": "https://img.cdn.test/balo.png"})
        ],
    )
    catalog = {
        ("meta", ad.library_id): ad for ad in (ad1, ad2, ad3, ad4)
    }
    service = _favorites_service(catalog, clock=clock)
    owner = _actor()

    for idx, lib in enumerate(("AD-1", "AD-2", "AD-3", "AD-4")):
        clock.advance(minutes=idx + 1)
        await service.save_favorite(
            owner,
            SaveFavoriteInput(
                platform="meta",
                library_id=lib,
                note="VIP" if lib in {"AD-1", "AD-4"} else None,
            ),
        )

    # Burst index DESC must put NULLS LAST (AD-1 90 -> AD-4 72 -> AD-2 55 -> AD-3 None)
    p1 = await service.list_favorites(
        owner,
        FavoritesQuery(sort_by="burst_index", sort_direction="desc", page_size=2),
    )
    assert [item.library_id for item in p1.items] == ["AD-1", "AD-4"]
    assert p1.has_more is True
    assert p1.next_cursor is not None
    p2 = await service.list_favorites(
        owner,
        FavoritesQuery(
            sort_by="burst_index",
            sort_direction="desc",
            page_size=2,
            cursor=p1.next_cursor,
        ),
    )
    assert [item.library_id for item in p2.items] == ["AD-2", "AD-3"]
    assert p2.has_more is False

    # Burst index ASC must ALSO put NULLS LAST (AD-2 55 -> AD-4 72 -> AD-1 90 -> AD-3 None)
    asc_page = await service.list_favorites(
        owner, FavoritesQuery(sort_by="burst_index", sort_direction="asc", page_size=10)
    )
    assert [item.library_id for item in asc_page.items] == ["AD-2", "AD-4", "AD-1", "AD-3"]

    # Filtering by Vietnamese keyword, media_type, and has_note
    balo_page = await service.list_favorites(
        owner,
        FavoritesQuery(keyword="chong nuoc", media_type="image", has_note=True),
    )
    assert [item.library_id for item in balo_page.items] == ["AD-4"]


@pytest.mark.asyncio
async def test_favorites_source_revocation_retention_campaign_and_cdn_downloads() -> None:
    clock = _MutableClock()
    active_ad = _rich_local_ad("AD-ACTIVE", provider="toolzerhub")
    revoked_ad = _rich_local_ad("AD-REVOKED", provider="prohibited_provider")
    expiring_ad = _rich_local_ad("AD-EXPIRING", provider="toolzerhub")

    policies = SourcePolicyRegistry(
        {
            "toolzerhub": _storable_policy("toolzerhub"),
            "prohibited_provider": _storable_policy(
                "prohibited_provider",
                storage_right="denied",
                permission_status="revoked",
            ),
        }
    )
    retention = {("meta", "AD-EXPIRING"): FIXED_NOW + timedelta(hours=2)}
    catalog = {
        ("meta", "AD-ACTIVE"): active_ad,
        ("meta", "AD-REVOKED"): revoked_ad,
        ("meta", "AD-EXPIRING"): expiring_ad,
    }
    service = _favorites_service(
        catalog, policy_registry=policies, retention=retention, clock=clock
    )
    owner = _actor()
    dl_actor = _download_actor(owner.tenant_id, owner.user_id)

    fav_active = (
        await service.save_favorite(
            owner, SaveFavoriteInput(platform="meta", library_id="AD-ACTIVE", note="Keep")
        )
    ).item
    fav_revoked = (
        await service.save_favorite(
            owner, SaveFavoriteInput(platform="meta", library_id="AD-REVOKED")
        )
    ).item
    fav_exp = (
        await service.save_favorite(
            owner, SaveFavoriteInput(platform="meta", library_id="AD-EXPIRING")
        )
    ).item

    # Revoked provider is redacted immediately, whereas expiring ad is still visible before expiry
    default_page = await service.list_favorites(owner)
    assert {item.library_id for item in default_page.items} == {"AD-ACTIVE", "AD-EXPIRING"}

    with pytest.raises(SavedAdSourceUnavailableError):
        await service.get_saved_ad_detail(owner, fav_revoked.favorite_id)

    # Advance past retention expiry -> now AD-EXPIRING must also be redacted cleanly
    clock.advance(hours=3)
    with_revoked = await service.list_favorites(
        owner, FavoritesQuery(include_revoked=True)
    )
    by_lib = {item.library_id: item for item in with_revoked.items}
    assert by_lib["AD-EXPIRING"].is_revoked_or_expired is True
    assert by_lib["AD-EXPIRING"].ad is None
    assert by_lib["AD-EXPIRING"].download_capabilities is None
    assert by_lib["AD-REVOKED"].is_revoked_or_expired is True
    assert by_lib["AD-REVOKED"].ad is None
    with pytest.raises(SavedAdSourceUnavailableError):
        await service.get_saved_ad_detail(owner, fav_exp.favorite_id)

    # Reuse Campaign Builder (TASK 13) offline from saved favorite
    plan = await service.build_campaign_from_favorite(
        owner,
        fav_active.favorite_id,
        plan_input=CampaignPlanInput(
            objective="traffic",
            target_metric="clicks",
            target_results=1000,
            creative_format="image",
            currency="USD",
            country_code="VN",
            source_provider="toolzerhub",
        ),
    )
    assert plan.auto_launch_enabled is False
    assert plan.total_budget.value is not None
    assert plan.total_budget.value > 0

    # Reuse TASK 04.4 Downloader (ONLY DIRECT_CDN_DOWNLOAD and HTTP_302_REDIRECT; zero proxy)
    caps = await service.inspect_saved_ad_downloads(
        owner, fav_active.favorite_id, download_actor=dl_actor
    )
    assert caps.has_video_download is True
    assert caps.has_image_download is True

    direct = await service.resolve_saved_ad_download(
        owner,
        fav_active.favorite_id,
        request=MediaDownloadRequest(
            source_surface="ad_card",
            delivery_method="DIRECT_CDN_DOWNLOAD",
            asset_kind="video",
        ),
        download_actor=dl_actor,
    )
    assert direct.http_status == 200
    assert direct.vps_proxy_used is False
    assert "hd_original.mp4" in direct.target_url

    redirect = await service.resolve_saved_ad_download(
        owner,
        fav_active.favorite_id,
        request=MediaDownloadRequest(
            source_surface="favorites",
            delivery_method="HTTP_302_REDIRECT",
            asset_kind="image",
        ),
        download_actor=dl_actor,
    )
    assert redirect.http_status == 302
    assert redirect.vps_proxy_used is False
    assert redirect.build_http_302_headers()["Location"] == redirect.target_url

    # Invalid delivery methods rejected cleanly by Pydantic schema
    with pytest.raises(ValidationError):
        MediaDownloadRequest(
            source_surface="favorites",
            delivery_method="STREAMING_PROXY",  # type: ignore[arg-type]
            asset_kind="video",
        )

    # Also verify non-null checks in service for missing Campaign / Growth / Related dependencies
    bare_service = FavoritesService(
        ad_catalog=catalog,
        policy_registry=policies,
        clock=clock,
    )
    with pytest.raises(FavoriteInvalidInputError):
        await bare_service.build_campaign_from_favorite(owner, fav_active.favorite_id)
