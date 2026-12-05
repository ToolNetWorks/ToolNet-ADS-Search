"""Offline contract tests for the parallel multi-source search merge and cursors."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.search.exceptions import InvalidPaginationError
from backend.app.services.search.local_schemas import (
    LocalFirstSearchRequest,
    LocalSearchQuery,
)
from backend.app.services.search.parallel import (
    ParallelSearchService,
    ParallelSearchState,
)
from tests.fixtures.collector import make_normalized_ad
from tests.fixtures.local_search import (
    make_local_first_response,
    make_local_query,
    make_local_search_ad,
    make_local_search_settings,
)

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _policy(
    provider: str,
    *,
    country: str | None = None,
    allow_display: bool = True,
    allow_creative_urls: bool = True,
) -> SourceStoragePolicy:
    return SourceStoragePolicy(
        provider=provider,
        storage_right="storable",
        retention_policy="until_expiry",
        retention_period_days=30,
        permission_status="operator_authorized",
        scope="offline_parallel_test",
        permission_reference="offline-parallel-test",
        allow_display=allow_display,
        allow_creative_urls=allow_creative_urls,
        allow_cdn_media_urls=False,
        allowed_countries=frozenset({country}) if country else None,
    )


def _settings(**overrides: Any):
    return make_local_search_settings(
        ads_live_requests_enabled=True,
        crawl_ads_enabled=True,
        meta_official_enabled=True,
        default_country="VN",
        **overrides,
    )


def _local(query: LocalSearchQuery, items=None, *, has_more: bool = False):
    return make_local_first_response(
        items or [], query=query, evaluated_at=NOW, has_more=has_more
    )


class FakeCrawl:
    configured = True

    def __init__(self, pages: dict[int, dict[str, Any]]) -> None:
        self.pages = pages
        self.calls: list[int] = []

    async def search_ads(self, **kwargs: Any) -> dict[str, Any] | None:
        if kwargs.get("cache_only"):
            return None
        offset = kwargs.get("offset", 0)
        self.calls.append(offset)
        return self.pages.get(offset)


class FakeMeta:
    configured = True

    def __init__(self, pages: dict[str | None, tuple[list[Any], str | None]]) -> None:
        self.pages = pages
        self.calls: list[str | None] = []

    async def archive_page(self, **kwargs: Any):
        cursor = kwargs.get("after")
        self.calls.append(cursor)
        return self.pages.get(cursor, ([], None))


class FakeGateway:
    def __init__(self, pages: dict[str | None, dict[str, Any]]) -> None:
        self.pages = pages
        self.calls: list[str | None] = []

    async def search_ads(self, **kwargs: Any):
        cursor = kwargs.get("cursor")
        self.calls.append(cursor)
        return {"data": self.pages.get(cursor), "cache": None}


def _crawl_ad(library_id: str, *, title: str, page_id: str = "7001") -> dict[str, Any]:
    return {
        "library_id": library_id,
        "page_id": page_id,
        "page_name": "Shop VN",
        "title": title,
        "body": title,
        "is_active": True,
        "publisher_platforms": ["facebook"],
        "snapshot": {
            "images": [{"original_image_url": f"https://cdn.example/{library_id}.jpg"}]
        },
    }


def _crawl_page(ads: list[dict[str, Any]], *, has_more: bool = False) -> dict[str, Any]:
    return {
        "ads": ads,
        "collected_at": NOW.isoformat(),
        "has_next_page": has_more,
    }


def _gateway_page(items: list[Any], *, cursor: str | None = None) -> dict[str, Any]:
    return {
        "provider": "toolzerhub",
        "count": len(items),
        "items": [item.model_dump() for item in items],
        "next_cursor": cursor,
        "has_more": cursor is not None,
    }


def _service(crawl=None, meta=None, gateway=None, *, policies: SourcePolicyRegistry):
    return ParallelSearchService(
        settings=_settings(),
        crawl_provider=crawl,
        meta_client=meta,
        gateway_client=gateway,
        policies=policies,
    )


@pytest.mark.asyncio
async def test_parallel_search_merges_sources_and_preserves_creative_media():
    query = make_local_query("Áo nam", country="VN")
    crawl = FakeCrawl(
        {
            0: _crawl_page(
                [_crawl_ad("9001", title="Áo nam cotton"), _crawl_ad("9002", title="Áo nam lụa")]
            )
        }
    )
    gateway_ad = make_normalized_ad("9003", provider="auto", title="Áo nam thể thao")
    gateway = FakeGateway({None: _gateway_page([gateway_ad])})
    policies = SourcePolicyRegistry(
        {
            "crawl_ads": _policy("crawl_ads", country="VN"),
            "toolzerhub": _policy("toolzerhub", country="VN"),
        }
    )
    service = _service(crawl, None, gateway, policies=policies)

    result, state = await service.search(
        _request(query), local_result=_local(query)
    )

    by_id = {item.library_id: item for item in result.items}
    assert set(by_id) == {"9001", "9002", "9003"}
    assert by_id["9001"].providers == ["crawl_ads"]
    assert by_id["9001"].images == ["https://cdn.example/9001.jpg"]
    assert by_id["9003"].providers == ["toolzerhub"]
    assert all(item.provider != "auto" for item in result.items)
    assert result.upstream_status == "succeeded"
    assert result.returned_count == 3
    assert result.has_more is False
    assert state.seen_library_ids == {"9001", "9002", "9003"}


@pytest.mark.asyncio
async def test_parallel_search_keeps_local_analytics_and_fills_reach_by_library_id():
    query = make_local_query("Áo nam", country="VN")
    local_ad = make_local_search_ad("9100", page_id="8100", provider="toolzerhub")
    upstream = make_normalized_ad(
        "9100",
        provider="crawl_ads",
        page_id="8100",
        title=None,
        body=None,
        eu_total_reach=4321,
        uk_total_reach=11,
    )
    crawl = FakeCrawl({0: _crawl_page([])})
    crawl.pages[0] = {
        "ads": [
            {
                "library_id": "9100",
                "page_id": "8100",
                "page_name": "Shop VN",
                "is_active": True,
                "publisher_platforms": ["facebook"],
                "transparency": {
                    "eu": {"available": True, "total_reach": 4321},
                    "uk": {"available": True, "total_reach": 11},
                },
            }
        ],
        "collected_at": NOW.isoformat(),
    }
    policies = SourcePolicyRegistry(
        {"crawl_ads": _policy("crawl_ads", country="VN")}
    )
    service = _service(crawl, None, None, policies=policies)

    result, _ = await service.search(_request(query), local_result=_local(query, [local_ad]))

    assert result.returned_count == 1
    merged = result.items[0]
    assert merged.library_id == "9100"
    assert merged.providers == ["crawl_ads", "toolzerhub"]
    assert merged.provider != "auto"
    assert merged.title == local_ad.title
    assert merged.analytics == local_ad.analytics
    assert merged.eu_total_reach == 4321
    assert merged.uk_total_reach == 11
    assert upstream.eu_total_reach == 4321


@pytest.mark.asyncio
async def test_meta_policy_without_media_permission_drops_creative_urls():
    query = make_local_query("Áo nam", country="PL")
    meta_ad = make_normalized_ad(
        "9200",
        provider="meta_official",
        page_id="8200",
        media=[{"type": "image", "url": "https://www.facebook.com/creative.jpg"}],
        eu_total_reach=999,
        uk_total_reach=7,
    )
    meta = FakeMeta({None: ([meta_ad], None)})
    policies = SourcePolicyRegistry(
        {"meta_official": _policy("meta_official", country="PL", allow_creative_urls=False)}
    )
    service = _service(None, meta, None, policies=policies)

    result, _ = await service.search(_request(query), local_result=_local(query))

    assert result.returned_count == 1
    item = result.items[0]
    assert item.provider == "meta_official"
    assert item.media == []
    assert item.images is None
    assert item.creative_media_types == []
    assert item.eu_total_reach == 999
    assert item.uk_total_reach == 7


@pytest.mark.asyncio
async def test_load_more_uses_per_provider_offset_and_drops_seen_ids():
    query = make_local_query("Áo nam", country="VN")
    # Crawl Ads only called on first page (offset=0); cursor doesn't advance.
    # Second page should return empty from crawl, relying on local search for pagination.
    crawl = FakeCrawl(
        {
            0: _crawl_page([_crawl_ad("9300", title="Áo nam page 1")], has_more=True),
            # Offset 1 not called - crawl provider returns None for offset > 0
        }
    )
    policies = SourcePolicyRegistry(
        {"crawl_ads": _policy("crawl_ads", country="VN")}
    )
    service = _service(crawl, None, None, policies=policies)

    first, state = await service.search(_request(query), local_result=_local(query))
    assert [item.library_id for item in first.items] == ["9300"]
    assert first.has_more is True
    assert state.crawl_offset == 1

    second_query = query.model_copy(update={"cursor": state.encode()})
    second, next_state = await service.search(
        _request(second_query),
        local_result=_local(second_query),
        state=state,
    )

    # Crawl Ads only called once (first page); subsequent pages use local search
    assert crawl.calls == [0]
    # Second page returns no new upstream results (crawl not called again)
    assert [item.library_id for item in second.items] == []
    assert second.has_more is False
    assert second.next_cursor is None
    assert next_state.crawl_offset == 1


@pytest.mark.asyncio
async def test_parallel_cursor_round_trip_and_fingerprint_guard():
    query = make_local_query("Áo nam", country="VN")
    state = ParallelSearchState(
        local_cursor="local-next",
        crawl_offset=5,
        meta_cursor="meta-next",
        gateway_offsets={"toolzerhub": 10},
        seen_library_ids={"1", "2"},
        query_fingerprint=ParallelSearchState.query_fingerprint_for(query),
    )
    encoded = state.encode()
    assert encoded.startswith("parallel.v1.")
    decoded = ParallelSearchState.decode_cursor(encoded)
    assert decoded is not None
    assert decoded.local_cursor == "local-next"
    assert decoded.crawl_offset == 5
    assert decoded.meta_cursor == "meta-next"
    assert decoded.gateway_offsets == {"toolzerhub": 10}
    assert decoded.seen_library_ids == {"1", "2"}
    assert decoded.query_fingerprint == state.query_fingerprint

    other = make_local_query("Quần jean", country="VN")
    service = _service(None, None, None, policies=SourcePolicyRegistry({}))
    with pytest.raises(InvalidPaginationError):
        await service.search(
            _request(other),
            local_result=_local(other),
            state=decoded,
        )


def _request(query: LocalSearchQuery):
    return LocalFirstSearchRequest(query=query, execution_mode="auto")
