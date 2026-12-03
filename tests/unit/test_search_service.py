import json
from dataclasses import replace

import httpx
import pytest
from pydantic import ValidationError

from backend.app.providers.gateway import (
    GatewayBusyError,
    GatewayProviderUnavailableError,
    GatewayQuotaExceededError,
    GatewayResponseError,
    GatewayTimeoutError,
    GatewayUnavailableError,
)
from backend.app.services.search import (
    AdDetailsQuery,
    PageAdsQuery,
    SearchQuery,
)
from backend.app.services.search.exceptions import (
    AdNotFoundError,
    InvalidPaginationError,
    NoNextPageError,
    PageContextRequiredError,
    UnsupportedFilterError,
    UnsupportedProviderError,
)
from backend.app.services.search.filters import TOOLZERHUB_CAPABILITIES, FilterValidator
from tests.fixtures.gateway import gateway_response, make_service


@pytest.mark.asyncio
async def test_keyword_search_uses_one_gateway_request_and_normalized_fixture(normalized_ads):
    service, calls = make_service(lambda _: gateway_response(normalized_ads, trace="kept"))
    result = await service.search(SearchQuery(keyword="may say"))

    assert len(calls) == 1
    body = json.loads(calls[0].content)
    assert body == {
        "provider": "toolzerhub", "country": "VN", "keyword": "may say",
        "active_status": "active", "media_type": "all", "exact_match": False, "page_size": 10,
    }
    assert result.data.items[0].library_id == normalized_ads[0]["library_id"]
    assert result.data.items[0].relevance.total > result.data.items[-1].relevance.total
    # Compare only the fields that the fixture explicitly sets (avoid new AdTransparency defaults)
    result_dump = result.data.items[0].model_dump(exclude={"relevance", "analytics"})
    for key, expected_value in normalized_ads[0].items():
        assert result_dump[key] == expected_value, f"Field {key} mismatch: {result_dump[key]} != {expected_value}"
    assert result.data.items[0].analytics.estimated_metrics.estimated_total_spend.value is None
    assert result.data.items[0].analytics.estimated_metrics.estimated_total_spend.reason_codes
    assert result.request_id == "offline-search"
    assert result.model_dump()["trace"] == "kept"
    assert service.gateway.settings.ads_live_requests_enabled is False


@pytest.mark.asyncio
async def test_product_search_ranks_product_name(normalized_ads):
    items = [
        {**normalized_ads[0], "library_id": "11", "title": "Phụ kiện", "body": "Máy sấy Electrolux"},
        {**normalized_ads[0], "library_id": "12", "title": "Máy sấy Electrolux", "body": "Ưu đãi"},
    ]
    service, calls = make_service(lambda _: gateway_response(items))
    result = await service.search(SearchQuery(keyword="may say electrolux", mode="product"))

    assert [ad.library_id for ad in result.data.items] == ["12", "11"]
    assert result.data.items[0].relevance.product_match == 35
    assert len(calls) == 1
    assert "mode" not in json.loads(calls[0].content)


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["giày đẹp", "giay dep", "GIA\u0300Y ĐE\u0323P"])
async def test_exact_search_uses_phrase_and_vietnamese_normalization(normalized_ads, query):
    service, calls = make_service(lambda _: gateway_response(normalized_ads))
    result = await service.search(SearchQuery(keyword=query, mode="exact"))

    assert [ad.library_id for ad in result.data.items] == ["795743223262903"]
    assert json.loads(calls[0].content)["exact_match"] is True
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_exact_match_flag_also_enforces_local_phrase_matching(normalized_ads):
    service, _ = make_service(lambda _: gateway_response(normalized_ads))
    result = await service.search(SearchQuery(keyword="giay dep", exact_match=True))
    assert [ad.library_id for ad in result.data.items] == ["795743223262903"]


@pytest.mark.asyncio
async def test_all_compatible_filters_are_forwarded_without_silent_changes():
    service, calls = make_service(lambda _: gateway_response([]))
    await service.search(SearchQuery(
        keyword="giày", country="us", active_status="inactive", media_type="video", page_size=4,
    ))
    body = json.loads(calls[0].content)
    assert body["country"] == "US"
    assert body["active_status"] == "inactive"
    assert body["media_type"] == "video"
    assert body["page_size"] == 4
    assert body["provider"] == "toolzerhub"
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("options,field", [
    ({"page_size": 11}, "page_size"),
    ({"media_type": "video"}, "media_type"),
    ({"active_status": "inactive"}, "active_status"),
    ({"country": "US"}, "country"),
    ({"mode": "exact"}, "exact_match"),
    ({"cursor": "opaque"}, "cursor"),
])
async def test_unsupported_filters_fail_before_http(options, field):
    profile = replace(
        TOOLZERHUB_CAPABILITIES,
        countries=frozenset({"VN"}),
        media_types=frozenset({"all", "image"}),
        active_statuses=frozenset({"all", "active"}),
        filters=TOOLZERHUB_CAPABILITIES.filters - {"exact_match", "cursor"},
    )
    service, calls = make_service(
        lambda _: pytest.fail("Invalid filter must not call Gateway"),
        filters=FilterValidator({"toolzerhub": profile}),
    )
    with pytest.raises(UnsupportedFilterError) as error:
        await service.search(SearchQuery(keyword="test", **options))
    assert error.value.field == field
    assert calls == []


@pytest.mark.asyncio
async def test_unknown_provider_does_not_discover_or_fallback():
    service, calls = make_service(lambda _: pytest.fail("No fallback or provider discovery"))
    with pytest.raises(UnsupportedProviderError):
        await service.search(SearchQuery(keyword="test", provider="unknown"))
    assert calls == []


@pytest.mark.parametrize("options", [
    {"keyword": " "}, {"keyword": "!!!"}, {"keyword": "a" * 251},
    {"keyword": "test", "page_size": 0}, {"keyword": "test", "page_size": 101},
    {"keyword": "test", "media_type": "meme"}, {"keyword": "test", "mode": "ai"},
    {"keyword": "test", "country": "Vietnam"}, {"keyword": "test", "cursor": ""},
    {"keyword": "test", "unsupported_filter": True},
])
def test_invalid_search_schema_is_rejected(options):
    with pytest.raises(ValidationError):
        SearchQuery(**options)


@pytest.mark.asyncio
async def test_duplicate_library_ids_are_removed(normalized_ads):
    items = [normalized_ads[0], normalized_ads[0], normalized_ads[1]]
    service, calls = make_service(lambda _: gateway_response(items))
    result = await service.search(SearchQuery(keyword="test"))
    assert [ad.library_id for ad in result.data.items] == [items[0]["library_id"], items[2]["library_id"]]
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_cursor_is_opaque_next_page_is_explicit_and_dedup_spans_pages(normalized_ads):
    cursor = " opaque/+== "
    responses = iter([
        gateway_response(normalized_ads[:2], cursor=cursor),
        gateway_response(normalized_ads[1:3], cache="hit"),
    ])
    service, calls = make_service(lambda _: next(responses))
    query = SearchQuery(keyword="test")
    first = await service.search(query)
    assert len(calls) == 1
    assert first.data.next_cursor == cursor
    state = type(first.data.pagination).model_validate_json(first.data.pagination.model_dump_json())
    second = await service.next_page(query, state)

    assert len(calls) == 2
    assert json.loads(calls[1].content)["cursor"] == cursor
    assert [ad.library_id for ad in second.data.items] == [normalized_ads[2]["library_id"]]
    assert second.data.next_cursor is None
    assert second.data.has_next_page is False
    assert second.cache == "hit"
    with pytest.raises(NoNextPageError):
        await service.next_page(query, second.data.pagination)
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [
    {"keyword": "different"}, {"country": "US"}, {"mode": "product"},
    {"page_size": 5}, {"active_status": "inactive"}, {"media_type": "video"},
])
async def test_pagination_cannot_change_query_or_filters(normalized_ads, changed):
    service, calls = make_service(lambda _: gateway_response(normalized_ads[:1], cursor="next"))
    first = await service.search(SearchQuery(keyword="test"))
    with pytest.raises(InvalidPaginationError):
        await service.next_page(SearchQuery(**{"keyword": "test", **changed}), first.data.pagination)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_mismatched_cursor_is_rejected_before_http():
    service, calls = make_service(lambda _: gateway_response([], cursor="next"))
    first = await service.search(SearchQuery(keyword="test"))
    with pytest.raises(InvalidPaginationError):
        await service.search(SearchQuery(keyword="test", cursor="wrong"), pagination=first.data.pagination)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("exact", [False, True])
async def test_empty_page_preserves_next_cursor(exact):
    service, calls = make_service(lambda _: gateway_response([], cursor="more"))
    result = await service.search(SearchQuery(keyword="test", exact_match=exact))
    assert result.data.items == []
    assert result.data.has_next_page is True
    assert result.data.next_cursor == "more"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_exact_filter_empty_result_does_not_fetch_more(normalized_ads):
    service, calls = make_service(lambda _: gateway_response(normalized_ads, cursor="more"))
    result = await service.search(SearchQuery(keyword="cụm từ không tồn tại", mode="exact"))
    assert result.data.items == []
    assert result.data.next_cursor == "more"
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("cache", ["hit", "miss", "stale", "bypass"])
async def test_gateway_cache_state_is_preserved(cache):
    service, calls = make_service(lambda _: gateway_response([], cache=cache))
    result = await service.search(SearchQuery(keyword="test"))
    assert result.cache == cache
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status,code,error", [
    (409, "CACHE_BUSY", GatewayBusyError),
    (429, "QUOTA_EXCEEDED", GatewayQuotaExceededError),
    (402, "QUOTA_EXCEEDED", GatewayQuotaExceededError),
    (503, "PROVIDER_UNAVAILABLE", GatewayProviderUnavailableError),
    (503, "UPSTREAM_ERROR", GatewayUnavailableError),
])
async def test_search_errors_are_sanitized_and_never_retried(status, code, error):
    service, calls = make_service(lambda _: httpx.Response(status, json={
        "success": False, "error": {"code": code, "message": "sensitive-provider-message"},
    }))
    with pytest.raises(error) as caught:
        await service.search(SearchQuery(keyword="test"))
    assert caught.value.code == code or code == "UPSTREAM_ERROR"
    assert "sensitive-provider-message" not in str(caught.value)
    assert "offline-test-key" not in str(caught.value)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_post_timeout_does_not_retry_or_fallback():
    def timeout(request):
        raise httpx.ReadTimeout("timeout", request=request)

    service, calls = make_service(timeout)
    with pytest.raises(GatewayTimeoutError):
        await service.search(SearchQuery(keyword="test"))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_page_ads_and_pagination_do_not_trigger_details(normalized_ads):
    page_id = normalized_ads[1]["page_id"]
    responses = iter([
        gateway_response([normalized_ads[1]], cursor="page-next", cache="stale"),
        gateway_response([normalized_ads[2]]),
    ])
    service, calls = make_service(lambda _: next(responses))
    query = PageAdsQuery(page_id=page_id, media_type="image", page_size=2)
    first = await service.get_page_ads(query)
    assert first.cache == "stale"
    assert first.data.items[0].relevance is None
    assert len(calls) == 1
    second = await service.next_page(query, first.data.pagination)
    assert second.data.items[0].library_id == normalized_ads[2]["library_id"]
    assert [call.url.path for call in calls] == ["/api/v1/ads/page"] * 2
    assert json.loads(calls[0].content)["active_status"] == "all"
    assert json.loads(calls[1].content)["cursor"] == "page-next"


@pytest.mark.asyncio
async def test_details_by_library_id_reuses_search_page_context(normalized_ads):
    ad = normalized_ads[0]
    responses = iter([
        gateway_response([ad]),
        httpx.Response(200, json={
            "success": True, "provider": "toolzerhub", "cache": "hit", "data": ad,
        }),
    ])
    service, calls = make_service(lambda _: next(responses))
    await service.search(SearchQuery(keyword="test"))
    assert len(calls) == 1
    result = await service.get_ad_details(AdDetailsQuery(library_id=ad["library_id"]))
    # Compare only the fields that the fixture explicitly sets (avoid new AdTransparency defaults)
    result_dump = result.data.model_dump(exclude={"analytics"})
    for key, expected_value in ad.items():
        assert result_dump[key] == expected_value, f"Field {key} mismatch: {result_dump[key]} != {expected_value}"
    assert result.data.analytics.performance_metrics.estimated_clicks.value is None
    assert result.data.analytics.performance_metrics.estimated_clicks.reason_codes
    assert result.cache == "hit"
    assert len(calls) == 2
    assert calls[1].url.path == "/api/v1/ads/details"
    assert json.loads(calls[1].content)["page_id"] == ad["page_id"]


@pytest.mark.asyncio
async def test_standalone_details_accepts_explicit_page_id(normalized_ads):
    ad = normalized_ads[0]
    service, calls = make_service(lambda _: httpx.Response(200, json={"success": True, "data": ad}))
    result = await service.get_ad_details(AdDetailsQuery(library_id=ad["library_id"], page_id=ad["page_id"]))
    assert result.data.library_id == ad["library_id"]
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_missing_page_context_does_not_make_a_lookup_request():
    service, calls = make_service(lambda _: pytest.fail("No automatic lookup"))
    with pytest.raises(PageContextRequiredError):
        await service.get_ad_details(AdDetailsQuery(library_id="123"))
    assert calls == []


@pytest.mark.asyncio
async def test_details_not_found_does_not_retry():
    service, calls = make_service(lambda _: httpx.Response(200, json={"success": True, "data": None}))
    with pytest.raises(AdNotFoundError):
        await service.get_ad_details(AdDetailsQuery(library_id="123", page_id="456"))
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reported_spend", [None, {"lower": 0, "upper": 19}])
async def test_source_and_available_impressions_are_preserved(normalized_ads, reported_spend):
    ad = {**normalized_ads[0], "impressions": {"lower": 100, "upper": 199}}
    if reported_spend is not None:
        ad.update(spend=reported_spend, currency="EUR")
    service, _ = make_service(lambda _: gateway_response([ad]))
    result = await service.search(SearchQuery(keyword="test"))
    saved = result.data.items[0].model_dump()
    assert saved["provider"] == ad["provider"]
    assert saved["impressions"] == ad["impressions"]
    assert saved["spend"] == reported_spend
    assert saved["spend_min"] == (reported_spend["lower"] if reported_spend else None)
    assert saved["spend_max"] == (reported_spend["upper"] if reported_spend else None)
    assert not {"views", "revenue", "ad_cost"} & saved.keys()


@pytest.mark.asyncio
async def test_missing_impressions_are_not_invented(normalized_ads):
    ad = normalized_ads[0]
    service, _ = make_service(lambda _: gateway_response([ad]))
    result = await service.search(SearchQuery(keyword="test"))
    assert result.data.items[0].provider == "toolzerhub"
    assert result.data.items[0].impressions is None


@pytest.mark.asyncio
async def test_raw_provider_data_is_not_normalized_by_search(raw_ads):
    service, calls = make_service(lambda _: gateway_response(raw_ads))
    with pytest.raises(GatewayResponseError):
        await service.search(SearchQuery(keyword="test"))
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [
    {"items": None}, {"items": [{"library_id": "1"}]},
    {"provider": "toolzerhub", "items": [], "has_more": True},
    {"provider": "toolzerhub", "items": [], "schema_version": "2.0"},
])
async def test_invalid_gateway_page_is_rejected(data):
    service, calls = make_service(lambda _: httpx.Response(200, json={"success": True, "data": data}))
    with pytest.raises(GatewayResponseError):
        await service.search(SearchQuery(keyword="test"))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_gateway_must_not_switch_the_selected_provider():
    service, calls = make_service(lambda _: gateway_response([], provider="another-provider"))
    with pytest.raises(GatewayResponseError):
        await service.search(SearchQuery(keyword="test"))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_auto_routing_accepts_gateway_selected_provider(normalized_ads):
    selected = {**normalized_ads[0], "provider": "serpapi"}
    response = gateway_response([selected], provider="serpapi")
    payload = json.loads(response.content)
    payload["data"]["provider"] = "serpapi"
    service, calls = make_service(lambda _: httpx.Response(200, json=payload))
    result = await service.search(SearchQuery(keyword="dép", provider="auto"))
    assert result.data.provider == "serpapi"
    assert json.loads(calls[0].content)["provider"] == "auto"
    assert "publisher_platforms" not in json.loads(calls[0].content)
