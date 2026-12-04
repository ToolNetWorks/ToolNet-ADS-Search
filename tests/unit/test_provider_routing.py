"""Offline routing tests for Meta Official first and Gateway supplementation."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import ProviderTimeoutError
from backend.app.providers.gateway import GatewayClient
from backend.app.schemas.ads import AdMedia, NormalizedAd
from backend.app.services.collector.policy import SourceStoragePolicy
from backend.app.services.search.provider_routing import (
    COMMERCIAL_MARKETS,
    OfficialFirstRouting,
)
from backend.app.services.search.schemas import PageAdsQuery, SearchQuery
from backend.app.services.search.service import SearchService
from tests.fixtures.collector import make_storable_policy

TOKEN = "offline-routing-token"

def make_settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "ads_live_requests_enabled": True,
        "meta_official_enabled": True,
        "meta_access_token": TOKEN,
        "ads_api_base_url": "https://ads-api.test",
        "ads_api_internal_key": "offline-test-key",
        "ads_api_timeout": 5,
    }
    values.update(overrides)
    return Settings(**values)

def make_policy(**overrides) -> SourceStoragePolicy:
    values = {"allowed_countries": frozenset(COMMERCIAL_MARKETS)}
    values.update(overrides)
    policy = make_storable_policy("meta_official", **values)
    return policy.model_copy(update={"allow_cdn_media_urls": True})

class StubMeta:
    def __init__(self, *, ads=None, error: Exception | None = None) -> None:
        self.settings = make_settings()
        self._ads = list(ads or [])
        self._error = error
        self.calls = 0
        self.configured = True

    async def archive(self, **_: Any) -> list[NormalizedAd]:
        self.calls += 1
        await asyncio.sleep(0)
        if self._error is not None:
            raise self._error
        return list(self._ads)

def complete_ad(
    library_id: str = "1001", page_id: str = "2001", provider: str = "meta_official",
    *, with_media: bool = True,
) -> NormalizedAd:
    return NormalizedAd(
        provider=provider,
        library_id=library_id,
        page_id=page_id,
        page_name="Shop",
        page_likes=0,
        title="Shoes",
        body="Leather shoes",
        description="Free shipping",
        cta_text="Shop now",
        landing_url="https://shop.example/product",
        media=[AdMedia(type="image", url="https://cdn.example/image.jpg")] if with_media else [],
        creative_variants=[{"title": "Shoes"}],
        target_gender="all",
        target_ages=["18-65"],
        target_locations=["DE"],
        eu_total_reach=100,
        age_country_gender_reach_breakdown=[{"country": "DE", "reach": 100}],
        beneficiary_payers=[{"beneficiary": "Shop"}],
        impressions={"lower": 1000, "upper": 2000},
        spend={"lower": 10, "upper": 20},
    )

def gateway_page(items: list[NormalizedAd], *, provider: str = "toolzerhub", cache: str = "hit"):
    return httpx.Response(
        200,
        json={
            "success": True,
            "provider": provider,
            "cache": cache,
            "data": {
                "schema_version": "1.0",
                "provider": provider,
                "items": [ad.model_dump(mode="json") for ad in items],
                "count": len(items),
            },
        },
    )

def make_gateway(handler, **overrides):
    calls: list[httpx.Request] = []

    def tracked(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    return GatewayClient(make_settings(**overrides), httpx.MockTransport(tracked)), calls

def test_eligibility_requires_commercial_market_live_token_and_no_cursor():
    meta = StubMeta(ads=[complete_ad()])
    routing = OfficialFirstRouting(meta, make_policy())

    assert routing.eligible(SearchQuery(provider="auto", country="DE", keyword="shoes")) is True
    assert routing.eligible(SearchQuery(provider="auto", country="VN", keyword="shoes")) is False
    assert routing.eligible(SearchQuery(provider="auto", country="DE", keyword="shoes", cursor="next")) is False

    meta.settings = make_settings(ads_live_requests_enabled=False)
    assert routing.eligible(SearchQuery(provider="auto", country="DE", keyword="shoes")) is False

    meta.settings = make_settings(meta_access_token=None)
    meta.configured = False  # type: ignore[assignment]
    assert routing.eligible(SearchQuery(provider="auto", country="DE", keyword="shoes")) is False

@pytest.mark.asyncio
async def test_cache_first_reuses_the_archive_page_without_a_second_meta_call():
    meta = StubMeta(ads=[complete_ad()])
    gateway, calls = make_gateway(lambda _: pytest.fail("complete archive must not call Gateway"))
    routing = OfficialFirstRouting(meta, make_policy())
    query = SearchQuery(provider="auto", country="DE", keyword="shoes")

    first = await routing.fetch(query, gateway, cache_only=False)
    second = await routing.fetch(query, gateway, cache_only=False)

    assert first["direct_archive"] is True
    assert second["cache"] == "hit"
    assert meta.calls == 1
    assert calls == []

@pytest.mark.asyncio
async def test_single_flight_coalesces_identical_concurrent_requests():
    meta = StubMeta(ads=[complete_ad()])
    gateway, _ = make_gateway(lambda _: pytest.fail("complete archive must not call Gateway"))
    routing = OfficialFirstRouting(meta, make_policy())
    query = SearchQuery(provider="auto", country="DE", keyword="shoes")

    first, second = await asyncio.gather(
        routing.fetch(query, gateway, cache_only=False),
        routing.fetch(query, gateway, cache_only=False),
    )

    assert first["data"]["count"] == second["data"]["count"] == 1
    assert meta.calls == 1

@pytest.mark.asyncio
async def test_vietnam_is_never_rewritten_to_an_eu_market_and_uses_gateway():
    meta = StubMeta(ads=[complete_ad()])
    gateway, calls = make_gateway(lambda _: gateway_page([complete_ad(provider="toolzerhub")]))
    routing = OfficialFirstRouting(meta, make_policy())
    query = SearchQuery(provider="auto", country="VN", keyword="shoes")

    response = await routing.fetch(query, gateway, cache_only=False)

    assert response["provider"] == "toolzerhub"
    assert meta.calls == 0
    assert len(calls) == 1
    body = json.loads(calls[0].content)
    assert body["country"] == "VN"
    assert body["provider"] == "auto"


@pytest.mark.asyncio
async def test_missing_media_probes_cache_before_one_live_supplement_for_concurrent_users():
    def handler(request):
        body = json.loads(request.content)
        assert body["provider"] == "toolzerhub"
        if body.get("cache_only"):
            return httpx.Response(200, json={"success": True, "cache": "miss", "data": None})
        return gateway_page([complete_ad(provider="toolzerhub")], cache="miss")

    meta = StubMeta(ads=[complete_ad(with_media=False)])
    gateway, calls = make_gateway(handler)
    routing = OfficialFirstRouting(meta, make_policy())
    query = SearchQuery(provider="auto", country="DE", keyword="shoes")
    responses = await asyncio.gather(*(routing.fetch(query, gateway, cache_only=False) for _ in range(12)))
    assert len(calls) == 2
    assert json.loads(calls[0].content)["cache_only"] is True
    assert not json.loads(calls[1].content).get("cache_only")
    assert meta.calls == 1
    assert all(response["data"]["items"][0]["media"] for response in responses)


@pytest.mark.asyncio
async def test_supplement_cache_failure_does_not_escalate_to_live():
    meta = StubMeta(ads=[complete_ad(with_media=False)])
    gateway, calls = make_gateway(lambda _: httpx.Response(503))
    response = await OfficialFirstRouting(meta, make_policy()).fetch(
        SearchQuery(provider="auto", country="DE", keyword="shoes"), gateway, cache_only=False,
    )
    assert response["data"]["items"][0]["title"] == "Shoes"
    assert len(calls) == 1 and json.loads(calls[0].content)["cache_only"] is True


@pytest.mark.asyncio
async def test_supplement_cache_miss_without_country_permission_never_calls_live():
    from tests.fixtures.collector import make_policy_registry

    meta = StubMeta(ads=[complete_ad(with_media=False)])
    gateway, calls = make_gateway(lambda _: httpx.Response(200, json={"success": True, "cache": "miss", "data": None}))
    routing = OfficialFirstRouting(meta, make_policy(), policies=make_policy_registry(
        make_storable_policy("toolzerhub", allowed_countries=frozenset({"VN"})),
    ))
    response = await routing.fetch(SearchQuery(provider="auto", country="DE", keyword="shoes"), gateway, cache_only=False)
    assert response["data"]["items"][0]["title"] == "Shoes"
    assert len(calls) == 1 and json.loads(calls[0].content)["cache_only"] is True

@pytest.mark.asyncio
async def test_meta_failure_falls_back_to_a_non_meta_gateway_provider():
    meta = StubMeta(error=ProviderTimeoutError())
    gateway, calls = make_gateway(lambda _: gateway_page([complete_ad(provider="toolzerhub")]))
    routing = OfficialFirstRouting(meta, make_policy())

    response = await routing.fetch(
        SearchQuery(provider="auto", country="DE", keyword="shoes"), gateway, cache_only=False,
    )

    assert response["provider"] == "toolzerhub"
    assert len(calls) == 1
    assert json.loads(calls[0].content)["provider"] == "toolzerhub"

@pytest.mark.asyncio
async def test_explicit_meta_provider_surfaces_the_typed_failure():
    meta = StubMeta(error=ProviderTimeoutError())
    gateway, _ = make_gateway(lambda _: pytest.fail("explicit Meta must not fall back"))
    routing = OfficialFirstRouting(meta, make_policy())

    with pytest.raises(ProviderTimeoutError):
        await routing.fetch(
            SearchQuery(provider="meta_official", country="DE", keyword="shoes"), gateway, cache_only=False,
        )

@pytest.mark.asyncio
async def test_missing_media_is_enriched_from_gateway_and_merged_by_library_and_page():
    official = complete_ad(with_media=False)
    meta = StubMeta(ads=[official])
    extra = complete_ad(provider="toolzerhub").model_copy(
        update={"title": "Gateway title", "media": [AdMedia(type="image", url="https://cdn.example/rich.jpg")]},
    )
    gateway, calls = make_gateway(lambda _: gateway_page([extra]))
    routing = OfficialFirstRouting(meta, make_policy())

    response = await routing.fetch(
        SearchQuery(provider="auto", country="DE", keyword="shoes"), gateway, cache_only=False,
    )

    assert len(calls) == 1
    assert json.loads(calls[0].content)["provider"] == "toolzerhub"
    assert response["data"]["provider"] == "auto"
    item = response["data"]["items"][0]
    assert item["title"] == "Shoes"
    assert item["media"][0]["url"] == "https://cdn.example/rich.jpg"
    assert item["field_sources"]["media"] == "toolzerhub"
    assert item["field_sources"]["title"] == "meta_official"
    assert response["supplement_cache"] == "hit"

@pytest.mark.asyncio
async def test_enriched_page_is_cached_and_not_resupplemented():
    official = complete_ad(with_media=False)
    meta = StubMeta(ads=[official])
    extra = complete_ad(provider="toolzerhub").model_copy(
        update={"media": [AdMedia(type="image", url="https://cdn.example/rich.jpg")]},
    )
    gateway, calls = make_gateway(lambda _: gateway_page([extra]))
    routing = OfficialFirstRouting(meta, make_policy())
    query = SearchQuery(provider="auto", country="DE", keyword="shoes")

    first = await routing.fetch(query, gateway, cache_only=False)
    second = await routing.fetch(query, gateway, cache_only=False)

    assert first["data"]["items"][0]["media"][0]["url"] == "https://cdn.example/rich.jpg"
    assert second["cache"] == "hit"
    assert second["data"]["items"][0]["media"][0]["url"] == "https://cdn.example/rich.jpg"
    assert len(calls) == 1
    assert meta.calls == 1

@pytest.mark.asyncio
async def test_supplement_never_merges_a_different_page_id_or_overwrites_with_null():
    official = complete_ad(with_media=False)
    meta = StubMeta(ads=[official])
    wrong_page = complete_ad(provider="toolzerhub", page_id="9999").model_copy(
        update={"media": [AdMedia(type="image", url="https://cdn.example/wrong.jpg")]},
    )
    null_title = complete_ad(provider="toolzerhub").model_copy(
        update={"title": None, "media": [AdMedia(type="image", url="https://cdn.example/right.jpg")]},
    )
    gateway, _ = make_gateway(lambda _: gateway_page([wrong_page, null_title]))
    routing = OfficialFirstRouting(meta, make_policy())

    response = await routing.fetch(
        SearchQuery(provider="auto", country="DE", keyword="shoes"), gateway, cache_only=False,
    )

    item = response["data"]["items"][0]
    assert item["title"] == "Shoes"
    assert item["media"][0]["url"] == "https://cdn.example/right.jpg"

@pytest.mark.asyncio
async def test_supplement_uses_serpapi_when_platform_filters_are_present():
    official = complete_ad(with_media=False)
    meta = StubMeta(ads=[official])
    extra = complete_ad(provider="serpapi").model_copy(
        update={"media": [AdMedia(type="image", url="https://cdn.example/serp.jpg")]},
    )
    gateway, calls = make_gateway(lambda _: gateway_page([extra], provider="serpapi"))
    routing = OfficialFirstRouting(meta, make_policy())

    await routing.fetch(
        SearchQuery(
            provider="auto", country="DE", keyword="shoes",
            publisher_platforms=["facebook", "instagram"],
        ),
        gateway,
        cache_only=False,
    )

    assert json.loads(calls[0].content)["provider"] == "serpapi"

@pytest.mark.asyncio
async def test_cache_only_reads_gateway_cache_without_calling_meta():
    meta = StubMeta(ads=[complete_ad()])
    gateway, calls = make_gateway(
        lambda _: gateway_page([complete_ad(provider="toolzerhub")], cache="hit"),
    )
    routing = OfficialFirstRouting(meta, make_policy())

    response = await routing.fetch(
        SearchQuery(provider="auto", country="DE", keyword="shoes"), gateway, cache_only=True,
    )

    assert meta.calls == 0
    assert len(calls) == 1
    assert json.loads(calls[0].content)["cache_only"] is True
    assert response["cache"] == "hit"

@pytest.mark.asyncio
async def test_search_service_accepts_the_direct_archive_envelope():
    meta = StubMeta(ads=[complete_ad()])
    gateway, _ = make_gateway(lambda _: pytest.fail("complete archive must not call Gateway"))
    routing = OfficialFirstRouting(meta, make_policy())
    service = SearchService(gateway, routing=routing)

    result = await service.search(SearchQuery(provider="auto", country="DE", keyword="shoes"))

    assert result.data.provider == "meta_official"
    assert result.data.items[0].provider == "meta_official"
    assert result.model_dump()["direct_archive"] is True

@pytest.mark.asyncio
async def test_page_query_with_cursor_is_not_sent_to_meta():
    meta = StubMeta(ads=[complete_ad()])
    gateway, calls = make_gateway(lambda _: gateway_page([]))
    routing = OfficialFirstRouting(meta, make_policy())
    query = PageAdsQuery(provider="auto", page_id="2001", country="DE", cursor="gw-cursor")

    await routing.fetch(query, gateway, cache_only=False)

    assert meta.calls == 0
    assert len(calls) == 1
