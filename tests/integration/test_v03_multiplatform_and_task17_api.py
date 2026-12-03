"""PG17 integration & API v1 contract tests for v0.3 Multi-Platform ADS Search & TASK 17 routes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError as PydanticValidationError

from backend.app.api.v1 import deps
from backend.app.main import create_app
from backend.app.schemas.ads import META_PUBLISHER_PLATFORMS
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.search import SearchQuery
from backend.app.services.collector import CollectorService, IngestAdsRequest
from backend.app.services.media.recognition_schemas import (
    AnalyzedVideoFrame,
    VideoProductRecognitionResult,
)
from backend.app.services.media.schemas import FrameQuality
from backend.app.services.search import LocalSearchFilters, LocalSearchQuery
from backend.app.services.vision import (
    KeywordSuggestions,
    ProductRecognition,
    ProductRecognitionResult,
)
from tests.fixtures.collector import (
    make_collector_settings,
    make_normalized_ad,
    make_policy_registry,
    make_storable_policy,
)
from tests.integration import test_database_foundation_postgres as postgres_fixtures
from tests.integration.test_estimation_postgres import (
    search_service,
    tx_factory,
)

allow_loopback_postgres = postgres_fixtures.allow_loopback_postgres
pg_engine = postgres_fixtures.pg_engine
pg_session_factory = postgres_fixtures.pg_session_factory


def test_six_platform_allowlist_validation_and_offline_search_endpoints(
    csrf_write_headers,
) -> None:
    # Reject unknown / fabricated publisher platform filter names fail-closed.
    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(publisher_platforms=["facebook", "unsupported_network"])

    # Accept all six canonical Meta platforms normalized consistently.
    f_all = LocalSearchFilters(
        publisher_platforms=[
            "Facebook",
            "Instagram",
            "WhatsApp",
            "Messenger",
            "Threads",
            "Audience_Network",
        ]
    )
    assert set(f_all.publisher_platforms) == set(META_PUBLISHER_PLATFORMS)

    app = create_app()
    actor = AuthenticatedActor(
        tenant_id=uuid4(),
        user_id=uuid4(),
        session_id=uuid4(),
        role="customer",
        email="dash@example.com",
        full_name="Dash User",
    )
    from backend.app.services.analytics.estimation import BenchmarkRegistry

    app.dependency_overrides[deps.get_current_actor] = lambda: actor
    app.dependency_overrides[deps.get_actor_entitlements] = (
        lambda: deps.ActorEntitlementBundle(plan_code="pro")
    )
    app.dependency_overrides[deps.get_active_benchmark_registry] = (
        lambda: BenchmarkRegistry()
    )
    mock_sub = AsyncMock()
    mock_sub.ensure_quota_available = AsyncMock(return_value=None)
    mock_sub.consume_customer_quota = AsyncMock(return_value=None)
    app.dependency_overrides[deps.get_subscription_service] = lambda: mock_sub

    try:
        with TestClient(app, headers=csrf_write_headers) as client:
            plat_resp = client.get("/api/v1/search/platforms")
            assert plat_resp.status_code == 200
            assert tuple(plat_resp.json()) == META_PUBLISHER_PLATFORMS

            # Offline default gate: image & url fail closed cleanly BEFORE touching AI/quota.
            buf = BytesIO()
            Image.new("RGB", (8, 8), color=(20, 20, 20)).save(buf, format="PNG")
            png_bytes = buf.getvalue()
            img_fail = client.post(
                "/api/v1/search/image",
                files={"file": ("item.png", png_bytes, "image/png")},
                data={"country": "VN"},
            )
            assert img_fail.status_code == 503
            assert img_fail.json()["error"]["code"] == "VISION_LIVE_REQUESTS_DISABLED"
            mock_sub.consume_customer_quota.assert_not_awaited()

            url_fail = client.post(
                "/api/v1/search/url",
                json={"url": "https://www.instagram.com/reel/C0123456789/", "country": "VN"},
            )
            assert url_fail.status_code == 503
            assert url_fail.json()["error"]["code"] == "VIDEO_URL_DISABLED"
            mock_sub.consume_customer_quota.assert_not_awaited()

            # Mocked recognition + local search + matching wires end-to-end cleanly.
            sample_recog = ProductRecognition(
                product_name="Binh giu nhiet inox",
                product_category="Gia dung",
                product_subcategory=None,
                brand=None,
                model_name=None,
                colors=["bac"],
                materials=["inox"],
                visible_text=[],
                distinguishing_features=[],
                primary_keyword="Binh giu nhiet inox",
                alternative_keywords_vi=["binh nuoc"],
                alternative_keywords_en=["insulated bottle"],
                confidence=0.92,
                uncertainties=[],
            )
            mock_recog = AsyncMock()
            mock_recog.recognize = AsyncMock(
                return_value=ProductRecognitionResult(
                    recognition=sample_recog,
                    keywords=KeywordSuggestions(
                        primary_keyword="Binh giu nhiet inox",
                        alternative_keywords_vi=["binh nuoc"],
                        alternative_keywords_en=["insulated bottle"],
                    ),
                    image_sha256="a" * 64,
                    search_queries=[SearchQuery(keyword="Binh giu nhiet inox", country="VN")],
                )
            )
            mock_video_recog = AsyncMock()
            mock_video_recog.recognize = AsyncMock(
                return_value=VideoProductRecognitionResult(
                    video_sha256="b" * 64,
                    duration_seconds=12.5,
                    analyzed_frames=(
                        AnalyzedVideoFrame(
                            timestamp_seconds=1.0,
                            sha256="c" * 64,
                            width=640,
                            height=640,
                            quality=FrameQuality(
                                brightness=0.5,
                                dark_fraction=0.05,
                                clipped_fraction=0.02,
                                sharpness=120.0,
                                detail_coverage=0.8,
                                score=0.9,
                            ),
                        ),
                    ),
                    recognition=sample_recog,
                    keywords=KeywordSuggestions(
                        primary_keyword="Binh giu nhiet inox",
                        alternative_keywords_vi=[],
                        alternative_keywords_en=[],
                    ),
                    search_queries=[SearchQuery(keyword="Binh giu nhiet inox", country="VN")],
                    elapsed_ms=12.0,
                )
            )
            mock_local = AsyncMock()
            from backend.app.services.search.local_schemas import (
                CoverageAssessment,
                FreshnessAssessment,
                LocalFirstSearchResponse,
            )

            mock_local.search = AsyncMock(
                return_value=LocalFirstSearchResponse(
                    items=[],
                    returned_count=0,
                    has_more=False,
                    next_cursor=None,
                    search_mode="local_only",
                    data_source="local",
                    freshness_status="empty",
                    coverage_status="empty",
                    last_observed_at=None,
                    upstream_attempted=False,
                    upstream_status="not_requested",
                    partial_result=False,
                    query_fingerprint="d" * 64,
                    freshness=FreshnessAssessment(
                        status="empty",
                        freshness_threshold_seconds=3600,
                        note="Empty local scope.",
                    ),
                    coverage=CoverageAssessment(
                        status="empty",
                        returned_count=0,
                        has_more=False,
                        min_results_threshold=1,
                        effective_min_results=1,
                        scope_description="Local PG",
                    ),
                )
            )
            app.dependency_overrides[deps.get_product_recognition_service] = lambda: mock_recog
            app.dependency_overrides[deps.get_video_recognition_service] = lambda: mock_video_recog
            app.dependency_overrides[deps.get_local_search_service] = lambda: mock_local

            img_ok = client.post(
                "/api/v1/search/image",
                files={"file": ("item.png", png_bytes, "image/png")},
                data={"country": "VN"},
            )
            assert img_ok.status_code == 200
            assert img_ok.json()["recognition"]["image_sha256"] == "a" * 64
            assert img_ok.json()["local_search"]["search_mode"] == "local_only"

            vid_ok = client.post(
                "/api/v1/search/video",
                files={"file": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 64, "video/mp4")},
                data={"country": "VN"},
            )
            assert vid_ok.status_code == 200
            assert vid_ok.json()["recognition"]["analyzed_frame_count"] == 1
            assert mock_sub.consume_customer_quota.await_count == 2
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_pg_all_six_platforms_single_card_no_double_count_and_destination_app(
    pg_session_factory,
) -> None:
    factory = pg_session_factory
    tx = tx_factory(factory)
    now = datetime(2026, 12, 2, 19, 0, 0, tzinfo=UTC)
    registry = make_policy_registry(make_storable_policy("toolzerhub"))
    collector = CollectorService(
        settings=make_collector_settings(), policy_registry=registry, session_factory=tx
    )

    ad_all_6 = make_normalized_ad(
        library_id="v03-all6-001",
        title="Kem chong nang da nang",
        platforms=[
            "Facebook",
            "Instagram",
            "WhatsApp",
            "Messenger",
            "Threads",
            "Audience_Network",
        ],
        message_destination_app="whatsapp",
        impressions={"lower": 1000, "upper": 2000},
        observed_at=now.isoformat(),
    )
    ad_missing_plat_with_wa_link = make_normalized_ad(
        library_id="v03-unknown-002",
        title="Kem chong nang khong ro nen tang",
        platforms=[],
        landing_url="https://wa.me/84900000001",
        impressions={"lower": 500, "upper": 900},
        observed_at=now.isoformat(),
    )

    await collector.ingest_ads(
        IngestAdsRequest(
            ads=[ad_all_6, ad_missing_plat_with_wa_link],
            provider="toolzerhub",
            response_received_at=now + timedelta(minutes=1),
        )
    )

    svc = search_service(factory, now=now + timedelta(minutes=2), registry=registry)

    # 1. Default All platforms search returns both ads; multi-platform ad is ONE single card
    default_res = await svc.search(
        LocalSearchQuery(keyword="Kem chong nang"), execution_mode="local_only"
    )
    assert len(default_res.items) == 2
    by_id = {item.library_id: item for item in default_res.items}

    all6_item = by_id["v03-all6-001"]
    assert set(all6_item.platforms) == set(META_PUBLISHER_PLATFORMS)
    assert all6_item.message_destination_app == "whatsapp"
    # Metrics stay exact per advertisement_id — NEVER multiplied x6 by 6 platforms!
    assert all6_item.impressions is not None
    assert all6_item.impressions.lower == 1000
    assert all6_item.impressions.upper == 2000

    # 2. Missing platforms remains [] (never fabricated 'facebook') and message_destination_app stays None (never inferred from wa.me)
    unknown_item = by_id["v03-unknown-002"]
    assert unknown_item.platforms == []
    assert unknown_item.message_destination_app is None

    # 3. Single & multi-select filter including WhatsApp
    wa_only = await svc.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(publisher_platforms=["whatsapp"])
        ),
        execution_mode="local_only",
    )
    assert [item.library_id for item in wa_only.items] == ["v03-all6-001"]

    match_all_6 = await svc.search(
        LocalSearchQuery(
            filters=LocalSearchFilters(
                publisher_platforms=list(META_PUBLISHER_PLATFORMS),
                publisher_platform_match_all=True,
            )
        ),
        execution_mode="local_only",
    )
    assert [item.library_id for item in match_all_6.items] == ["v03-all6-001"]
