"""Synthetic REST contract tests; no crawler, Meta or Gateway network access."""

import asyncio
from datetime import datetime

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import ProviderResponseError, ProviderUnavailableError
from backend.app.providers.crawl_ads.client import (
    CrawlAdsBlockedError,
    CrawlAdsProvider,
)
from backend.app.providers.crawl_ads.normalization import normalize_ad
from backend.app.providers.usage import count_provider_requests
from backend.app.services.collector.transparency import regional_reach_evidence


def settings(**updates):
    return Settings(_env_file=None, **{
        "crawl_ads_enabled": True, "crawl_ads_api_key": "offline-crawl-key", "ads_live_requests_enabled": True,
        **updates,
    })


def ready(**updates):
    return {"status": "ready", "api_key_configured": True, "checks": {"upstream_access_available": True}, **updates}


def document():
    return {"library_id": "123456789", "association": "verified_id", "source": "graphql_http",
        "collected_at": "2026-12-04T12:00:00+00:00", "provenance": {},
        "ad": {"library_id": "123456789", "page": {"id": "987654321", "name": "Synthetic shop", "likes": 0},
               "is_active": False, "publisher_platforms": ["FACEBOOK", "INSTAGRAM"], "collation_count": 2},
        "creative": {"content": {"body": "Áo thun cotton", "title": "Áo thun", "destination_url": "https://shop.example/ao"},
            "snapshot": {}, "cta": {"text": "Shop now", "type": "SHOP_NOW"},
            "images": [{"original_url": "https://scontent.fbcdn.net/image.jpg?oh=signed&oe=ffff"}],
            "videos": [{"hd_url": "https://video.fbcdn.net/video.mp4", "preview_image_url": "https://scontent.fbcdn.net/thumb.jpg"}],
            "variants": [{"body": "Áo thun xanh", "title": "Blue", "image": {"original_url": "https://scontent.fbcdn.net/blue.jpg"}}],
            "group": {"id": "group-123", "ad_count": 2, "related_library_ids": ["123456788"], "versions": []}},
        "transparency": {"eu": {"available": True, "total_reach": 0, "target_ages": {"min": 18, "max": 65, "label": "18-65+"},
            "target_gender": "All", "target_locations": [{"name": "PL", "excluded": False}, {"name": "DE", "excluded": True}],
            "age_country_gender_reach_breakdown": [{"country": "PL", "age_gender_breakdowns": [{"age_range": "18-24", "male": 0, "female": None}]}],
            "reach_by_country": {"PL": {"reach": 0, "missing_cells": 1}}},
            "uk": {"available": True, "total_reach": 7, "target_ages": {"min": 25, "max": 55, "label": "25-55"}}},
        "payer_beneficiary": {"pairs": [{"payer": "Payer", "beneficiary": "Shop"}], "payers": ["Payer"], "beneficiaries": ["Shop"]}}


def test_document_maps_creatives_transparency_group_and_source_without_summing_reach():
    ad = normalize_ad(document())
    assert ad.body == "Áo thun cotton" and ad.page_id == "987654321"
    assert ad.page_likes == 0 and ad.is_active is False
    assert ad.cta_text == "Shop now" and ad.landing_url == "https://shop.example/ao"
    assert {m.type for m in ad.media} == {"image", "video"} and ad.thumbnails
    assert ad.creative_variants[0]["media"][0]["url"].endswith("blue.jpg")
    assert ad.collation_id == "group-123" and ad.collation_count == 2
    assert ad.grouped_ad_ids == ["123456788"] and ad.ad_variant_count is None
    assert ad.eu_total_reach == 0 and ad.uk_total_reach == 7 and ad.total_reach is None
    assert ad.target_age_min == 18 and ad.target_age_max == 65
    assert ad.target_locations == [{"name": "PL", "excluded": False}]
    assert ad.excluded_locations == [{"name": "DE", "excluded": True}]
    assert ad.age_country_gender_reach_breakdown[0]["age_gender_breakdowns"][0]["female"] is None
    assert ad.regional_audience[1]["target_age_min"] == 25
    assert ad.beneficiary_payers == [{"payer": "Payer", "beneficiary": "Shop"}]
    evidence = regional_reach_evidence(ad, platform="meta", observed_at=datetime.fromisoformat(ad.observed_at))
    assert [e.metric_scope.geographic_scope for e in evidence] == ["region:EU", "region:UK"]
    assert set(ad.field_sources.values()) == {"crawl_ads"}


def test_summary_maps_snapshot_without_inventing_details_and_removes_secret_urls():
    ad = normalize_ad({"library_id": "123456789", "page_id": "987654321", "page_name": "Shop",
        "snapshot": {"body": {"text": "Áo thun"}, "title": "offline-crawl-key",
            "link_url": "https://evil.example/?access_token=secret", "images": [{"original_image_url": "https://scontent.fbcdn.net/a.jpg"}]}},
        collected_at="2026-12-04T12:00:00+00:00", secret="offline-crawl-key")
    assert ad.body == "Áo thun" and ad.title is None and ad.landing_url is None
    assert len(ad.media) == 1 and ad.eu_total_reach is None and ad.uk_total_reach is None
    assert ad.creative_variants is None and ad.publisher_platforms == []
    assert "offline-crawl-key" not in ad.model_dump_json()


@pytest.mark.parametrize("updates", [{"association": "unverified_record_id"}, {"library_id": "bad"},
    {"ad": {"library_id": "99999"}}, {"collected_at": "2026-12-04"}])
def test_unverified_or_mismatched_identity_and_unattested_timestamp_are_rejected(updates):
    with pytest.raises(ProviderResponseError):
        normalize_ad({**document(), **updates})


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,kwargs", [
    ("search_ads", "/v1/meta/ads/search", {"keyword": "Áo thun", "country": "VN"}),
    ("get_page_ads", "/v1/meta/pages/987654321/ads", {"page_id": "987654321", "country": "VN"}),
    ("get_ad_details", "/v1/meta/ads/123456789", {"library_id": "123456789"}),
    ("get_transparency", "/v1/meta/ads/123456789/transparency", {"library_id": "123456789"}),
    ("get_creatives", "/v1/meta/ads/123456789/creatives", {"library_id": "123456789"}),
    ("search_pages", "/v1/meta/pages/search", {"keyword": "Shop", "country": "VN"}),
])
async def test_six_endpoints_use_header_auth_no_retry_and_coalesced_cached_get(method, path, kwargs):
    requests = []
    async def handler(request):
        requests.append(request)
        await asyncio.sleep(0)
        assert request.method == "GET" and request.headers["X-API-Key"] == "offline-crawl-key"
        assert "offline-crawl-key" not in str(request.url)
        return httpx.Response(200, json=ready() if request.url.path == "/ready" else {"result": "ok"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        provider = CrawlAdsProvider(settings(), http)
        with count_provider_requests() as calls:
            results = await asyncio.gather(*(getattr(provider, method)(**kwargs) for _ in range(12)))
        assert all(result == {"result": "ok"} for result in results)
        assert [r.url.path for r in requests] == ["/ready", path]
        assert calls["crawl_ads"] == 1
        assert (await getattr(provider, method)(**kwargs, cache_only=True)) == {"result": "ok"}
        assert len(requests) == 2
        params = requests[-1].url.params
        assert "refresh" not in params
        if method in {"search_ads", "get_page_ads"}:
            assert params["include_details"] == "false"


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [ready(status="not_ready"), ready(checks={"upstream_access_available": False})])
async def test_not_ready_never_dispatches_a_data_request(response):
    requests = []
    def handler(request):
        requests.append(request.url.path)
        return httpx.Response(200, json=response)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        provider = CrawlAdsProvider(settings(), http)
        with pytest.raises(ProviderUnavailableError):
            await provider.get_ad_details("123456789")
    assert requests == ["/ready"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,error", [(403,"denied"), (502,"278"), (502,"upstream_blocked"), (502,"upstream_circuit_open")])
async def test_denial_latches_without_retry_or_other_endpoint_probe(status, error):
    requests = []
    def handler(request):
        requests.append(request.url.path)
        return httpx.Response(200, json=ready()) if request.url.path == "/ready" else httpx.Response(status, json={"error":error})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        provider = CrawlAdsProvider(settings(), http)
        with pytest.raises(CrawlAdsBlockedError):
            await provider.get_ad_details("123456789")
        with pytest.raises(ProviderUnavailableError):
            await provider.get_creatives("123456789")
    assert requests == ["/ready", "/v1/meta/ads/123456789"]


@pytest.mark.asyncio
async def test_cache_only_miss_does_not_probe_network_and_bad_id_is_rejected():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("Network forbidden"))) as http:
        provider = CrawlAdsProvider(settings(), http)
        assert await provider.get_ad_details("123456789", cache_only=True) is None
        with pytest.raises(ProviderResponseError):
            await provider.get_ad_details("../../ready")


@pytest.mark.asyncio
@pytest.mark.parametrize("base", ["https://evil.example", "http://169.254.169.254:80", "http://127.0.0.1:8090?key=secret"])
async def test_key_never_sent_to_non_internal_or_credential_url(base):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("Key recipient forbidden"))) as http:
        provider = CrawlAdsProvider(settings(crawl_ads_base_url=base), http)
        assert await provider.ready() is False


@pytest.mark.parametrize(("raw", "expected"), [
    ({"impressions_text": "< 1K", "impressions_index": 5}, (None, 1000)),
    ({"impressions_text": None, "impressions_index": 5}, None),
    ({"impressions_text": "rank 5"}, None),
])
def test_document_maps_only_published_impression_text(raw, expected):
    doc = document()
    doc["ad"]["impressions_with_index"] = raw
    ad = normalize_ad(doc)
    assert ((ad.impressions.lower, ad.impressions.upper) if ad.impressions else None) == expected
