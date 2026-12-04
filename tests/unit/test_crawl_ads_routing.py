"""Offline multi-provider routing tests, using synthetic contract responses."""

import asyncio
import json

import httpx
import pytest

from backend.app.core.exceptions import ProviderResponseError
from backend.app.providers.crawl_ads.client import CrawlAdsProvider
from backend.app.providers.gateway import GatewayClient
from backend.app.providers.usage import count_provider_requests
from backend.app.services.search.crawl_routing import CrawlAdsRouting
from backend.app.services.search.enrichment import merge_official_ad
from backend.app.services.search.filters import FilterValidator
from backend.app.services.search.provider_routing import OfficialFirstRouting
from backend.app.services.search.schemas import (
    AdDetailsQuery,
    PageAdsQuery,
    SearchQuery,
)
from backend.app.services.search.service import SearchService
from tests.fixtures.collector import make_policy_registry, make_storable_policy
from tests.unit.test_crawl_ads_provider import document, ready, settings
from tests.unit.test_provider_routing import (
    StubMeta,
    complete_ad,
    gateway_page,
    make_policy,
)


def policies(*, crawl_country="VN", gateway_country="VN"):
    return make_policy_registry(
        make_storable_policy("crawl_ads", allowed_countries=frozenset({crawl_country})),
        make_storable_policy("toolzerhub", allowed_countries=frozenset({gateway_country})),
        make_storable_policy("meta_official", allowed_countries=frozenset({"PL"})),
    )


def search_payload(*, cursor=None, duplicate=False):
    row = {"library_id":"123456789", "page_id":"987654321", "page_name":"Synthetic shop",
           "snapshot":{"body":{"text":"Áo thun cotton"}, "title":"Áo thun"}}
    return {"ads": [row,row] if duplicate else [row], "country":"VN", "collected_at":"2026-12-04T12:00:00+00:00",
            "cursor":cursor, "has_next_page":cursor is not None}


@pytest.mark.asyncio
async def test_vn_prefers_crawl_eu_keeps_meta_and_complete_result_never_calls_gateway():
    requests=[]
    def handler(request):
        requests.append(request.url.path)
        payload=search_payload()
        full=document()
        full['ad']['spend']='100'
        payload['ads']=[full]
        return httpx.Response(200,json=ready() if request.url.path=="/ready" else payload)
    config=settings(ads_api_internal_key="offline-gateway-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        crawl=CrawlAdsRouting(CrawlAdsProvider(config,http),policies())
        meta=StubMeta(ads=[complete_ad()])
        routing=OfficialFirstRouting(meta,make_policy(),policies=policies(),crawl=crawl)
        gateway=GatewayClient(config,httpx.MockTransport(lambda _:pytest.fail("Complete primary must not call Gateway")))
        service=SearchService(gateway,routing=routing)
        with count_provider_requests() as calls:
            vn=await service.search(SearchQuery(provider="auto",country="VN",keyword="Áo thun"))
            repeat=await service.cached_search(SearchQuery(provider="auto",country="VN",keyword="Áo thun"))
        eu=await service.search(SearchQuery(provider="auto",country="PL",keyword="Shoes"))
    assert vn.data.provider=="crawl_ads" and repeat.cache=="hit"
    assert eu.data.provider=="meta_official" and meta.calls==1
    assert requests==["/ready","/v1/meta/ads/search"] and calls["crawl_ads"]==1 and calls["gateway"]==0


@pytest.mark.asyncio
async def test_missing_fields_supplement_once_merge_identity_preserve_primary_and_reuse_for_concurrent_users():
    requests=[]
    def crawler(request):
        requests.append(request.url.path)
        return httpx.Response(200,json=ready() if request.url.path=="/ready" else search_payload(duplicate=True))
    gateway_calls=[]
    def supplement(request):
        payload=json.loads(request.content);gateway_calls.append(payload)
        if payload.get("cache_only"):
            return httpx.Response(200,json={"success":True,"cache":"miss","data":None})
        return gateway_page([complete_ad("123456789","987654321",provider="toolzerhub")])
    config=settings(ads_api_internal_key="offline-gateway-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(crawler)) as http:
        routing=CrawlAdsRouting(CrawlAdsProvider(config,http),policies())
        query=SearchQuery(provider="auto",country="VN",keyword="Áo thun")
        gateway=GatewayClient(config,httpx.MockTransport(supplement))
        results=await asyncio.gather(*(routing.fetch(query,gateway,cache_only=False) for _ in range(12)))
        cached=await routing.fetch(query,gateway,cache_only=True)
    assert len(requests)==2 and len(gateway_calls)==2
    assert gateway_calls[0]["cache_only"] is True and not gateway_calls[1].get("cache_only")
    assert all(result["data"]["count"]==1 for result in results)
    ad=cached["data"]["items"][0]
    assert ad["title"]=="Áo thun" and ad["field_sources"]["title"]=="crawl_ads"
    assert ad["media"] and ad["field_sources"]["media"]=="toolzerhub"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["not_ready","down","403"])
async def test_crawl_unavailable_falls_back_without_meta_or_retry(failure):
    requests=[]
    def crawler(request):
        requests.append(request.url.path)
        if failure=="down":raise httpx.ConnectError("offline service down")
        if request.url.path=="/ready":return httpx.Response(200,json=ready(status="not_ready" if failure=="not_ready" else "ready"))
        return httpx.Response(403,json={"error":"upstream_blocked"})
    gateway_calls=[]
    def fallback(request):
        gateway_calls.append(json.loads(request.content))
        return gateway_page([complete_ad(provider="toolzerhub")])
    config=settings(ads_api_internal_key="offline-gateway-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(crawler)) as http:
        meta=StubMeta()
        routing=OfficialFirstRouting(meta,make_policy(),crawl=CrawlAdsRouting(CrawlAdsProvider(config,http),policies()))
        result=await routing.fetch(SearchQuery(provider="auto",country="VN",keyword="Shoes"),GatewayClient(config,httpx.MockTransport(fallback)),cache_only=False)
    assert result["provider"]=="toolzerhub" and meta.calls==0
    assert len(requests)==(2 if failure=="403" else 1) and len(gateway_calls)==1


@pytest.mark.asyncio
async def test_country_permission_denies_crawl_before_even_readiness():
    config=settings(ads_api_internal_key="offline-gateway-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:pytest.fail("Denied country must not call Crawl Ads"))) as http:
        crawl=CrawlAdsRouting(CrawlAdsProvider(config,http),policies(crawl_country="PL"))
        assert await crawl.fetch(SearchQuery(provider="auto",country="VN",keyword="Shoes"),GatewayClient(config),cache_only=False) is None


@pytest.mark.asyncio
async def test_gateway_live_supplement_requires_own_source_grant():
    calls=[]
    def gateway(request):
        payload=json.loads(request.content);calls.append(payload)
        assert payload["cache_only"] is True
        return httpx.Response(200,json={"success":True,"cache":"miss","data":None})
    config=settings(ads_api_internal_key="offline-gateway-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=ready() if r.url.path=="/ready" else search_payload()))) as http:
        routing=CrawlAdsRouting(CrawlAdsProvider(config,http),policies(gateway_country="PL"))
        result=await routing.fetch(SearchQuery(provider="auto",country="VN",keyword="Áo thun"),GatewayClient(config,httpx.MockTransport(gateway)),cache_only=False)
    assert result["data"]["count"]==1 and len(calls)==1


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint",["details","page"])
async def test_lazy_detail_or_page_identity_is_required(endpoint):
    config=settings(ads_api_internal_key="offline-gateway-key")
    raw=document() if endpoint=="details" else search_payload()
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=ready() if r.url.path=="/ready" else raw))) as http:
        crawl=CrawlAdsRouting(CrawlAdsProvider(config,http),policies())
        query=(AdDetailsQuery(provider="crawl_ads",country="VN",library_id="123456789",page_id="111111") if endpoint=="details" else
               PageAdsQuery(provider="crawl_ads",country="VN",page_id="111111"))
        with pytest.raises(ProviderResponseError):
            await crawl.fetch(query,GatewayClient(config),cache_only=False)


@pytest.mark.asyncio
async def test_crawl_cursor_is_bound_to_query_and_never_forwarded_to_gateway():
    config=settings(ads_api_internal_key="offline-gateway-key")
    raw=search_payload(cursor="opaque-next")
    requests=[]
    def handler(request):
        requests.append(request)
        return httpx.Response(200,json=ready() if request.url.path=="/ready" else raw)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        crawl=CrawlAdsRouting(CrawlAdsProvider(config,http),policies())
        query=SearchQuery(provider="crawl_ads",country="VN",keyword="Áo thun")
        first=await crawl.fetch(query,GatewayClient(config),cache_only=False)
        cursor=first["data"]["next_cursor"]
        assert cursor.startswith("crawl.v1.")
        raw=search_payload()
        await crawl.fetch(query.model_copy(update={"cursor":cursor}),GatewayClient(config),cache_only=False)
        assert requests[-1].url.params["cursor"]=="opaque-next"
        with pytest.raises(ProviderResponseError):
            await crawl.fetch(query.model_copy(update={"cursor":cursor,"keyword":"Other"}),GatewayClient(config),cache_only=False)
        assert crawl.eligible(query.model_copy(update={"cursor":"gateway-cursor"})) is False


def test_merge_preserves_non_null_zero_false_and_never_adds_regional_totals():
    from backend.app.providers.crawl_ads.normalization import normalize_ad
    primary=normalize_ad(document())
    secondary=complete_ad("123456789","987654321",provider="toolzerhub").model_copy(update={"eu_total_reach":99,"uk_total_reach":100,"title":None})
    merged=merge_official_ad(primary,secondary)
    assert merged.eu_total_reach==0 and merged.uk_total_reach==7 and merged.is_active is False
    assert merged.title==primary.title
    assert merge_official_ad(primary,secondary.model_copy(update={"page_id":"11111"}))==primary
    FilterValidator().validate(AdDetailsQuery(provider="crawl_ads",library_id="123456789",page_id="987654321"),"details")
