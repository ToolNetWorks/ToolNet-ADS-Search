import json
from dataclasses import replace

import httpx
import pytest

from backend.app.providers.gateway import GatewayResponseError
from backend.app.services.search import AdDetailsQuery, PageAdsQuery, SearchQuery
from backend.app.services.search.exceptions import (
    NoNextPageError,
    PageContextRequiredError,
    UnsupportedFilterError,
)
from backend.app.services.search.filters import (
    RAPIDAPI_CAPABILITIES,
    TOOLZERHUB_CAPABILITIES,
    FilterValidator,
)
from tests.fixtures.gateway import gateway_response, make_service


@pytest.mark.asyncio
async def test_has_more_false_keeps_gateway_cursor_but_prevents_continuation():
    response = gateway_response([], cursor="last-page-cursor")
    payload = response.json()
    payload["data"]["has_more"] = False
    service, calls = make_service(lambda _: httpx.Response(200, json=payload))

    query = SearchQuery(keyword="test")
    result = await service.search(query)
    assert result.data.next_cursor == "last-page-cursor"
    assert result.data.has_more is False
    assert result.data.has_next_page is False
    with pytest.raises(NoNextPageError):
        await service.next_page(query, result.data.pagination)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("cursor,expected", [(None, False), ("next", True)])
async def test_unknown_has_more_uses_cursor_without_inventing_one(cursor, expected):
    payload = gateway_response([], cursor=cursor).json()
    payload["data"]["has_more"] = None
    service, calls = make_service(lambda _: httpx.Response(200, json=payload))
    result = await service.search(SearchQuery(keyword="test"))
    assert result.data.has_more is None
    assert result.data.has_next_page is expected
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_gateway_normalization_metadata_survives_local_dedup(normalized_ads):
    ad = normalized_ads[0]
    payload = gateway_response([ad, ad]).json()
    payload["data"].update(skipped_count=2, duplicate_count=3)
    service, _ = make_service(lambda _: httpx.Response(200, json=payload))
    result = await service.search(SearchQuery(keyword="test"))
    assert result.data.schema_version == "1.0"
    assert result.data.count == 1
    assert result.data.skipped_count == 2
    assert result.data.duplicate_count == 4


@pytest.mark.asyncio
async def test_missing_page_id_is_valid_normalized_data_without_detail_context(normalized_ads):
    ad = {**normalized_ads[0], "page_id": None}
    service, calls = make_service(lambda _: gateway_response([ad]))
    result = await service.search(SearchQuery(keyword="test"))
    assert result.data.items[0].page_id is None
    with pytest.raises(PageContextRequiredError):
        await service.get_ad_details(AdDetailsQuery(library_id=ad["library_id"]))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_explicit_details_page_context_allows_missing_normalized_page_id(normalized_ads):
    ad = {**normalized_ads[0], "page_id": None}
    service, calls = make_service(lambda _: httpx.Response(200, json={"success": True, "data": ad}))
    result = await service.get_ad_details(AdDetailsQuery(library_id=ad["library_id"], page_id="123"))
    assert result.data.page_id is None
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_configured_provider_is_sent_once_without_default_fanout(normalized_ads):
    provider = "offline-configured-provider"
    ad = {**normalized_ads[0], "provider": provider}
    payload = gateway_response([ad], provider=provider).json()
    payload["data"]["provider"] = provider
    service, calls = make_service(
        lambda _: httpx.Response(200, json=payload),
        filters=FilterValidator({provider: TOOLZERHUB_CAPABILITIES}),
    )
    result = await service.search(SearchQuery(keyword="test", provider=provider))
    assert result.provider == provider
    assert result.data.items[0].provider == provider
    assert json.loads(calls[0].content)["provider"] == provider
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_filters_are_validated_per_operation():
    profile = replace(
        TOOLZERHUB_CAPABILITIES,
        operation_filters={"page": frozenset({"country", "active_status", "page_size"})},
    )
    service, calls = make_service(
        lambda _: pytest.fail("Unsupported operation filter must not call Gateway"),
        filters=FilterValidator({"toolzerhub": profile}),
    )
    with pytest.raises(UnsupportedFilterError) as error:
        await service.get_page_ads(PageAdsQuery(page_id="123", media_type="video"))
    assert error.value.field == "media_type"
    assert calls == []


def test_rapidapi_platform_filter_requires_an_explicit_capability_mapping():
    query = SearchQuery(
        keyword="shoes",
        provider="rapidapi",
        publisher_platforms=["facebook", "instagram"],
    )
    with pytest.raises(UnsupportedFilterError) as error:
        FilterValidator().validate(query, "search")
    assert error.value.field == "publisher_platforms"

    configured_capabilities = replace(
        RAPIDAPI_CAPABILITIES,
        filters=RAPIDAPI_CAPABILITIES.filters | {"publisher_platforms"},
    )
    FilterValidator({"rapidapi": configured_capabilities}).validate(query, "search")


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [
    {"library_id": "999"}, {"page_id": "999"}, {"provider": "other"},
    {"media": [{"type": "image", "url": 123}]},
    {"impressions": {"lower": "unknown"}},
])
async def test_invalid_or_mismatched_details_are_rejected_once(normalized_ads, changes):
    ad = normalized_ads[0]
    payload = {**ad, **changes}
    service, calls = make_service(lambda _: httpx.Response(200, json={"success": True, "data": payload}))
    with pytest.raises(GatewayResponseError):
        await service.get_ad_details(AdDetailsQuery(library_id=ad["library_id"], page_id=ad["page_id"]))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_repeated_continuation_cursor_is_rejected():
    service, calls = make_service(lambda _: gateway_response([], cursor="same"))
    with pytest.raises(GatewayResponseError):
        await service.search(SearchQuery(keyword="test", cursor="same"))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_wrong_fanpage_response_is_rejected(normalized_ads):
    service, calls = make_service(lambda _: gateway_response([normalized_ads[0]]))
    with pytest.raises(GatewayResponseError):
        await service.get_page_ads(PageAdsQuery(page_id="123"))
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_gateway_response_must_respect_requested_result_limit(normalized_ads):
    service, calls = make_service(lambda _: gateway_response(normalized_ads[:2]))
    with pytest.raises(GatewayResponseError):
        await service.search(SearchQuery(keyword="test", page_size=1))
    assert len(calls) == 1
