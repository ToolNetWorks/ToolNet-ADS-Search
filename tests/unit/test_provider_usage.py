"""Offline tests for per-provider request attribution."""

from __future__ import annotations

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.core.exceptions import ProviderAuthenticationError
from backend.app.providers.gateway import GatewayClient
from backend.app.providers.meta_official.client import MetaOfficialClient
from backend.app.providers.usage import count_provider_requests, record_provider_request

TOKEN = "offline-usage-token"

def make_settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "ads_live_requests_enabled": True,
        "meta_official_enabled": True,
        "meta_access_token": TOKEN,
        "ads_api_base_url": "https://ads-api.test",
        "ads_api_internal_key": "offline-test-key",
    }
    values.update(overrides)
    return Settings(**values)

def test_context_counter_attributes_meta_and_gateway_separately():
    with count_provider_requests() as counts:
        record_provider_request("meta_official", "ads_archive")
        record_provider_request("gateway", "/api/v1/ads/search", cache_only=True)
        record_provider_request("meta_official", "ads_archive")

    assert counts["meta_official"] == 2
    assert counts["gateway"] == 1

def test_nested_contexts_do_not_leak_counts():
    with count_provider_requests() as outer:
        record_provider_request("gateway", "/api/v1/ads/search")
        with count_provider_requests() as inner:
            record_provider_request("meta_official", "ads_archive")
        record_provider_request("gateway", "/api/v1/ads/page")

    assert inner["meta_official"] == 1
    assert outer["gateway"] == 2
    assert outer["meta_official"] == 0

def test_recording_outside_a_context_is_a_noop():
    record_provider_request("gateway", "/api/v1/ads/search")

@pytest.mark.asyncio
async def test_gateway_client_records_each_attempt_under_the_context():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "provider": "toolzerhub", "data": {"items": []}})

    client = GatewayClient(make_settings(), httpx.MockTransport(handler))
    with count_provider_requests() as counts:
        await client.search_ads("shoes", provider="toolzerhub")

    assert counts["gateway"] == 1
    assert counts["meta_official"] == 0

@pytest.mark.asyncio
async def test_meta_client_records_the_attempt_before_a_typed_failure():
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "expired"}})

    client = MetaOfficialClient(
        make_settings(),
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    with count_provider_requests() as counts, pytest.raises(ProviderAuthenticationError):
        await client.archive(country="DE", active_status="active", limit=5, keyword="shoes")

    assert counts["meta_official"] == 1
