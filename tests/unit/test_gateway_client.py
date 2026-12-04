import json

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import LiveRequestsDisabledError, ValidationError
from backend.app.providers.gateway import (
    GatewayAuthenticationError,
    GatewayBusyError,
    GatewayClient,
    GatewayPermissionError,
    GatewayResponseError,
    GatewayTimeoutError,
    GatewayUnavailableError,
)

TEST_KEY = "gateway-test-key"


def make_client(handler, *, api_key=TEST_KEY):
    settings = Settings(
        _env_file=None,
        ads_api_base_url="https://ads-api.test",
        ads_api_internal_key=api_key,
        ads_api_timeout=120,
        ads_api_max_attempts=1,
    )
    return GatewayClient(settings, httpx.MockTransport(handler))


def successful_response(cache="miss"):
    return httpx.Response(
        200,
        json={
            "success": True,
            "request_id": "request-test",
            "provider": "toolzerhub",
            "cache": cache,
            "data": {"items": []},
        },
    )


@pytest.mark.asyncio
async def test_list_providers_uses_internal_key():
    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/api/v1/providers"
        assert request.headers["X-Internal-API-Key"] == TEST_KEY
        assert request.headers["Accept"] == "application/json"
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": [
                    {
                        "slug": "toolzerhub",
                        "name": "ToolzerHub",
                        "kind": "toolzerhub",
                        "capabilities": ["meta_search"],
                        "mapping_configured": True,
                    }
                ],
            },
        )

    result = await make_client(handler).list_providers()

    assert result["success"] is True
    assert result["data"][0]["slug"] == "toolzerhub"


@pytest.mark.asyncio
async def test_search_ads_posts_gateway_schema_and_response():
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/api/v1/ads/search"
        assert request.headers["X-Internal-API-Key"] == TEST_KEY
        assert request.read()
        body = json.loads(request.content)
        assert body["keyword"] == "shoes"
        assert body["provider"] == "toolzerhub"
        assert body["country"] == "VN"
        return successful_response()

    result = await make_client(handler).search_ads(" shoes ")

    assert result["request_id"] == "request-test"
    assert result["provider"] == "toolzerhub"
    assert result["cache"] == "miss"
    assert result["data"] == {"items": []}


@pytest.mark.asyncio
async def test_details_and_page_use_gateway_endpoints():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        assert request.method == "POST"
        assert request.headers["X-Internal-API-Key"] == TEST_KEY
        return successful_response("hit")

    client = make_client(handler)

    details = await client.get_ad_details("123", "456")
    page = await client.get_page_ads("456", page_size=5)

    assert paths == ["/api/v1/ads/details", "/api/v1/ads/page"]
    assert details["cache"] == "hit"
    assert page["cache"] == "hit"


@pytest.mark.asyncio
@pytest.mark.parametrize("cache", ["hit", "miss", "stale", "bypass"])
async def test_all_supported_cache_states(cache):
    client = make_client(lambda request: successful_response(cache))

    result = await client.search_ads("shoes")

    assert result["cache"] == cache


@pytest.mark.asyncio
async def test_cache_busy_is_a_sanitized_409():
    def handler(request):
        return httpx.Response(
            409,
            json={
                "success": False,
                "error": {
                    "code": "CACHE_BUSY",
                    "message": "in progress",
                },
            },
        )

    with pytest.raises(GatewayBusyError) as error:
        await make_client(handler).search_ads("shoes")

    assert error.value.status_code == 409
    assert error.value.code == "CACHE_BUSY"
    assert TEST_KEY not in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,error",
    [
        (401, GatewayAuthenticationError),
        (403, GatewayPermissionError),
        (503, GatewayUnavailableError),
        (504, GatewayTimeoutError),
    ],
)
async def test_gateway_http_errors_are_mapped(status, error):
    client = make_client(
        lambda request: httpx.Response(status, text="sensitive body")
    )

    with pytest.raises(error) as result:
        await client.list_providers()

    assert "sensitive body" not in str(result.value)
    assert TEST_KEY not in str(result.value)


@pytest.mark.asyncio
async def test_post_timeout_is_not_retried():
    attempts = 0

    def handler(request):
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("sensitive timeout", request=request)

    with pytest.raises(GatewayTimeoutError):
        await make_client(handler).search_ads("shoes")

    assert attempts == 1


@pytest.mark.asyncio
async def test_missing_key_fails_before_network_request():
    def unexpected_request(request):
        pytest.fail("An unconfigured client must not make requests")

    with pytest.raises(GatewayUnavailableError):
        await make_client(unexpected_request, api_key="").list_providers()


@pytest.mark.asyncio
async def test_invalid_success_response_is_rejected():
    client = make_client(lambda request: httpx.Response(200, json={"success": True}))

    with pytest.raises(GatewayResponseError):
        await client.list_providers()


@pytest.mark.asyncio
async def test_invalid_search_is_rejected_without_request():
    def unexpected_request(request):
        pytest.fail("Invalid requests must fail before network access")

    with pytest.raises(ValidationError):
        await make_client(unexpected_request).search_ads(" ")


def test_gateway_defaults_match_production_configuration():
    settings = Settings(_env_file=None)

    assert settings.ads_api_base_url == (
        "https://toolnet-ads-api.onrender.com"
    )
    assert settings.ads_api_timeout == 120
    assert settings.ads_api_max_attempts == 1


@pytest.mark.asyncio
async def test_unmocked_gateway_is_blocked_when_live_requests_are_disabled():
    settings = Settings(
        _env_file=None,
        ads_api_base_url="https://ads-api.test",
        ads_api_internal_key=TEST_KEY,
        ads_live_requests_enabled=False,
    )

    with pytest.raises(LiveRequestsDisabledError):
        await GatewayClient(settings).search_ads("shoes")


@pytest.mark.asyncio
async def test_cache_only_details_and_page_use_auto_without_retry():
    payloads = []

    def handler(request):
        payloads.append(json.loads(request.content))
        return successful_response("miss")

    client = make_client(handler)
    await client.get_ad_details("123", "456", provider="auto", cache_only=True)
    await client.get_page_ads("456", provider="auto", cache_only=True)
    assert len(payloads) == 2
    assert all(body["provider"] == "auto" and body["cache_only"] is True for body in payloads)


@pytest.mark.asyncio
async def test_wrong_issued_key_is_rejected_before_http():
    client = make_client(lambda _: pytest.fail("Out-of-scope credential sent to Gateway"))
    client.settings.ads_api_expected_key_sha256 = "0" * 64
    with pytest.raises(GatewayAuthenticationError):
        await client.get_ad_details("123", "456", provider="auto", cache_only=True)
@pytest.mark.asyncio
async def test_live_disabled_still_allows_cache_only_without_live_escalation():
    import httpx

    from backend.app.core.exceptions import LiveRequestsDisabledError

    settings = Settings(_env_file=None, ads_api_base_url="https://toolnet-ads-api.onrender.com",
                        ads_api_internal_key="offline-test-key", ads_live_requests_enabled=False)
    calls = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: calls.append(request) or httpx.Response(
        200, json={"success": True, "cache": "miss", "data": None},
    ))) as http:
        gateway = GatewayClient(settings, client=http)
        assert (await gateway.get_ad_details("123", "456", cache_only=True))["data"] is None
        with pytest.raises(LiveRequestsDisabledError):
            await gateway.get_ad_details("123", "456")
    assert len(calls) == 1
