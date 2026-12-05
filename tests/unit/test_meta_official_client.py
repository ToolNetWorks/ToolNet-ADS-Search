"""Offline contract tests for the direct Meta Ad Library transport."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import (
    LiveRequestsDisabledError,
    ProviderAuthenticationError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from backend.app.providers.meta_official.client import MetaOfficialClient
from backend.app.providers.meta_official.normalization import FIELD_NAMES, normalize_ad
from backend.app.providers.usage import count_provider_requests

TOKEN = "offline-meta-token"

def make_settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "ads_live_requests_enabled": True,
        "meta_official_enabled": True,
        "meta_access_token": TOKEN,
        "ads_api_timeout": 5,
    }
    values.update(overrides)
    return Settings(**values)

def raw_ad(**overrides):
    payload = {
        "id": "123456789",
        "page_id": "987654321",
        "page_name": "Offline Shop",
        "ad_creative_bodies": ["Body copy"],
        "ad_creative_link_titles": ["Title copy"],
        "ad_creative_link_descriptions": ["Description copy"],
        "ad_creative_link_captions": ["shop.example"],
        "ad_snapshot_url": (
            "https://www.facebook.com/ads/archive/render_ad/?id=123456789"
            f"&access_token={TOKEN}"
        ),
        "target_ages": ["18-65"],
        "target_gender": "All",
        "target_locations": [{"name": "Germany", "type": "country"}],
        "eu_total_reach": 4321,
        "age_country_gender_reach_breakdown": [
            {"age": "18-24", "country": "DE", "gender": "female", "reach": 10}
        ],
        "beneficiary_payers": [{"beneficiary": "Offline Shop", "payer": "Offline Shop"}],
        "total_reach_by_location": [{"country": "DE", "reach": 4321}],
        "publisher_platforms": ["FACEBOOK", "INSTAGRAM"],
        "ad_delivery_start_time": "2026-01-01",
        "ad_delivery_stop_time": "2026-02-01",
        "impressions": {"lower_bound": "1000", "upper_bound": "2000"},
        "spend": {"lower_bound": "10", "upper_bound": "20"},
        "estimated_audience_size": 5000,
        "currency": "EUR",
    }
    payload.update(overrides)
    return payload

def make_client(handler, **overrides) -> MetaOfficialClient:
    return MetaOfficialClient(
        make_settings(**overrides),
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

@pytest.mark.asyncio
async def test_archive_uses_pinned_endpoint_bearer_token_and_documented_fields():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["request"] = request
        return httpx.Response(200, json={"data": [raw_ad()]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = MetaOfficialClient(make_settings(), http)
        with count_provider_requests() as counts:
            ads = await client.archive(
                country="DE", active_status="active", limit=10, keyword="shoes",
                publisher_platforms=["facebook", "instagram"],
            )

    request = seen["request"]
    assert request.method == "GET"
    assert request.url.scheme == "https"
    assert request.url.host == "graph.facebook.com"
    assert request.url.path == "/v27.0/ads_archive"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in str(request.url)
    assert json.loads(request.url.params["ad_reached_countries"]) == ["DE"]
    assert request.url.params["ad_type"] == "ALL"
    assert request.url.params["ad_active_status"] == "ACTIVE"
    assert request.url.params["search_terms"] == "shoes"
    assert request.url.params["limit"] == "10"
    assert set(request.url.params["fields"].split(",")) == set(FIELD_NAMES)
    assert json.loads(request.url.params["publisher_platforms"]) == ["FACEBOOK", "INSTAGRAM"]
    assert counts["meta_official"] == 1

    assert len(ads) == 1
    ad = ads[0]
    assert ad.provider == "meta_official"
    assert ad.library_id == "123456789"
    assert ad.page_id == "987654321"
    assert ad.body == "Body copy"
    assert ad.title == "Title copy"
    assert ad.description == "Description copy"
    assert ad.snapshot_url == "https://www.facebook.com/ads/archive/render_ad/?id=123456789"
    assert ad.publisher_platforms == ["facebook", "instagram"]
    assert ad.eu_total_reach == 4321
    assert ad.target_gender == "All"
    assert ad.impressions is not None and (ad.impressions.lower, ad.impressions.upper) == (1000, 2000)
    assert ad.spend is not None and (ad.spend.lower, ad.spend.upper) == (10, 20)
    assert ad.estimated_audience_size == 5000
    assert ad.field_sources and set(ad.field_sources.values()) == {"meta_official"}
    assert TOKEN not in ad.model_dump_json()

@pytest.mark.asyncio
async def test_page_archive_uses_search_page_ids_and_drops_other_pages():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["request"] = request
        return httpx.Response(200, json={"data": [raw_ad(), raw_ad(id="2", page_id="999")]})

    client = make_client(handler)
    ads = await client.archive(
        country="GB", active_status="all", limit=5, page_id="987654321",
    )

    assert "search_terms" not in seen["request"].url.params
    assert json.loads(seen["request"].url.params["search_page_ids"]) == ["987654321"]
    assert [ad.page_id for ad in ads] == ["987654321"]

@pytest.mark.asyncio
async def test_live_disabled_and_missing_token_never_reach_network():
    def handler(_: httpx.Request) -> httpx.Response:
        pytest.fail("disabled client must not call Meta")

    client = make_client(handler, ads_live_requests_enabled=False)
    with pytest.raises(LiveRequestsDisabledError):
        await client.archive(country="DE", active_status="active", limit=5, keyword="shoes")

    missing = make_client(handler, meta_access_token=None)
    with pytest.raises(ProviderUnavailableError):
        await missing.archive(country="DE", active_status="active", limit=5, keyword="shoes")

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response,error",
    [
        (httpx.Response(401, json={"error": {"message": "expired"}}), ProviderAuthenticationError),
        (httpx.Response(403, json={"error": {"message": "denied"}}), ProviderAuthenticationError),
        (httpx.Response(500, json={"error": {"message": "down"}}), ProviderUnavailableError),
        (httpx.Response(200, json={"data": "not-a-list"}), ProviderResponseError),
        (httpx.Response(200, content=b"not-json"), ProviderResponseError),
    ],
)
async def test_provider_failures_are_typed(response, error):
    client = make_client(lambda _: response)
    with pytest.raises(error):
        await client.archive(country="DE", active_status="active", limit=5, keyword="shoes")

@pytest.mark.asyncio
async def test_timeout_is_typed():
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    client = make_client(handler)
    with pytest.raises(ProviderTimeoutError):
        await client.archive(country="DE", active_status="active", limit=5, keyword="shoes")

@pytest.mark.asyncio
async def test_missing_identity_or_search_scope_is_rejected_before_network():
    def handler(_: httpx.Request) -> httpx.Response:
        pytest.fail("invalid request must not call Meta")

    client = make_client(handler)
    with pytest.raises(ProviderResponseError):
        await client.archive(country="DE", active_status="active", limit=5)

@pytest.mark.asyncio
async def test_invalid_identities_are_dropped_and_unsafe_snapshot_urls_removed():
    rows = [
        raw_ad(id="not-numeric"),
        raw_ad(page_id=""),
        raw_ad(id="1", page_id="2", ad_snapshot_url="https://evil.example/steal?id=1"),
        raw_ad(id="3", page_id="4"),
    ]
    client = make_client(lambda _: httpx.Response(200, json={"data": rows}))
    ads = await client.archive(country="DE", active_status="active", limit=10, keyword="shoes")
    assert [ad.library_id for ad in ads] == ["1", "3"]
    assert all(ad.snapshot_url is None for ad in ads if ad.library_id == "1")

def test_reach_by_location_maps_gb_to_uk_without_double_counting_eu():
    ad = normalize_ad(
        raw_ad(
            eu_total_reach=39,
            total_reach_by_location=[
                {"key": "EU", "value": 999},
                {"key": "GB", "value": 6},
                {"key": "BR", "value": 2},
                {"key": "XX", "value": 5},
            ],
            age_country_gender_reach_breakdown=[
                {"country": "DE", "age_gender_breakdowns": [{"age_range": "25-34", "male": 1}]},
                {"country": "US", "age_gender_breakdowns": [{"age_range": "25-34", "male": 2}]},
                {"country": "BR", "age_gender_breakdowns": [{"age_range": "35-44", "male": 2}]},
                {"country": "GB", "age_gender_breakdowns": [{"age_range": "35-44", "female": 6}]},
            ],
        ),
        observed_at=datetime.now(UTC),
        token=TOKEN,
        active_status="active",
    )
    assert ad is not None
    assert ad.eu_total_reach == 39
    assert ad.uk_total_reach == 6
    assert ad.global_reach is None
    assert ad.total_reach_by_location == [
        {"location": "EU", "reach": 39},
        {"location": "UK", "reach": 6},
        {"location": "BR", "reach": 2},
    ]
    regions = {item["scope"]: item for item in ad.regional_audience or []}
    assert set(regions) == {"EU", "UK", "BR"}
    assert regions["EU"]["total_reach"] == 39
    assert regions["UK"]["total_reach"] == 6
    assert regions["BR"]["total_reach"] == 2
    assert [cell["country"] for cell in regions["EU"]["age_country_gender_reach_breakdown"]] == ["DE"]
    assert [cell["country"] for cell in regions["UK"]["age_country_gender_reach_breakdown"]] == ["GB"]
    assert [cell["country"] for cell in regions["BR"]["age_country_gender_reach_breakdown"]] == ["BR"]
    assert ad.audience_delivery_scope == "EU"


def test_absent_spend_impressions_and_eu_reach_stay_null():
    ad = normalize_ad(
        raw_ad(
            eu_total_reach=None,
            spend=None,
            impressions=None,
            estimated_audience_size=None,
            total_reach_by_location=[{"key": "GB", "value": 6}],
        ),
        observed_at=datetime.now(UTC),
        token=TOKEN,
        active_status="active",
    )
    assert ad is not None
    assert ad.spend is None and ad.impressions is None
    assert ad.eu_total_reach is None and ad.global_reach is None
    assert ad.uk_total_reach == 6
    assert ad.total_reach is None


def test_normalization_discards_token_echo_and_accepts_library_snapshot_path():
    raw = raw_ad(
        page_name=f"Shop {TOKEN}",
        ad_snapshot_url="https://www.facebook.com/ads/library/?id=123456789",
    )
    ad = normalize_ad(
        raw,
        observed_at=datetime.now(UTC),
        token=TOKEN,
        active_status="active",
    )
    assert ad is not None
    assert ad.page_name is None
    assert TOKEN not in ad.model_dump_json()
    assert ad.snapshot_url == "https://www.facebook.com/ads/archive/render_ad/?id=123456789"
