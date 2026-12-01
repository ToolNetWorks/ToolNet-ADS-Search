import httpx

from backend.app.core.config import Settings
from backend.app.providers.gateway import GatewayClient
from backend.app.services.search import SearchService


def gateway_response(items, *, cursor=None, cache="miss", **extra):
    return httpx.Response(
        200,
        json={
            "success": True,
            "request_id": "offline-search",
            "provider": "toolzerhub",
            "cache": cache,
            "data": {
                "schema_version": "1.0",
                "provider": "toolzerhub",
                "items": items,
                "count": len(items),
                "skipped_count": 0,
                "duplicate_count": 0,
                "next_cursor": cursor,
                "has_more": cursor is not None,
            },
            **extra,
        },
    )


def make_service(handler, *, filters=None):
    calls = []

    def tracked(request):
        calls.append(request)
        assert request.url.host == "ads-api.test"
        assert request.method == "POST"
        assert request.url.path in {
            "/api/v1/ads/search",
            "/api/v1/ads/page",
            "/api/v1/ads/details",
        }
        return handler(request)

    settings = Settings(
        _env_file=None,
        ads_api_base_url="https://ads-api.test",
        ads_api_internal_key="offline-test-key",
        ads_live_requests_enabled=False,
    )
    gateway = GatewayClient(settings, httpx.MockTransport(tracked))
    return SearchService(gateway, filters), calls
