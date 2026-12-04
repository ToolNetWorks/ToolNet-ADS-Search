from collections import OrderedDict
from typing import Any

from pydantic import ValidationError as SchemaValidationError

from backend.app.providers.gateway import GatewayClient, GatewayResponseError
from backend.app.providers.gateway.schemas import GatewayAdsPage
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.analytics import AdAnalytics
from backend.app.services.search.exceptions import (
    AdNotFoundError,
    NoNextPageError,
    PageContextRequiredError,
)
from backend.app.services.search.filters import FilterValidator
from backend.app.services.search.pagination import (
    query_fingerprint,
    unique_ads,
    validate_pagination,
)
from backend.app.services.search.provider_routing import OfficialFirstRouting
from backend.app.services.search.relevance import (
    matches_exact_phrase,
    rank_ads,
)
from backend.app.services.search.schemas import (
    AdDetailsQuery,
    AdDetailsResponse,
    AnalyzedAd,
    PageAdsQuery,
    PaginationState,
    SearchAd,
    SearchQuery,
    SearchResponse,
    SearchResults,
)


class SearchService:
    """Validate and rank provider pages under the submitted search contract."""

    MAX_PAGE_CONTEXTS = 1000

    def __init__(
        self,
        gateway: GatewayClient,
        filters: FilterValidator | None = None,
        *, routing: OfficialFirstRouting | None = None,
    ) -> None:
        self.routing = routing
        self.gateway = gateway
        self.filters = filters or FilterValidator()
        self._page_contexts: OrderedDict[tuple[str, str], str] = OrderedDict()

    async def _page(self, query: SearchQuery | PageAdsQuery, *, cache_only: bool = False) -> dict[str, Any]:
        if self.routing is not None:
            return await self.routing.fetch(query, self.gateway, cache_only=cache_only)
        params = query.model_dump(exclude={"mode"})
        if cache_only:
            params["cache_only"] = True
        if isinstance(query, SearchQuery):
            return await self.gateway.search_ads(**params)
        return await self.gateway.get_page_ads(**params)

    async def search(
        self,
        query: SearchQuery,
        *,
        pagination: PaginationState | None = None,
        match_query: SearchQuery | None = None,
    ) -> SearchResponse:
        self.filters.validate(query, "search")
        seen = validate_pagination(query, pagination)
        # Pass all query fields including publisher_platforms to gateway
        response = await self._page(query)
        return self._search_response(response, query, seen, match_query=match_query)

    async def cached_search(
        self, query: SearchQuery, *, match_query: SearchQuery | None = None,
    ) -> SearchResponse | None:
        self.filters.validate(query, "search")
        response = await self._page(query, cache_only=True)
        if response.get("cache") == "miss" and response.get("data") is None:
            return None
        if response.get("cache") not in {"hit", "stale"}:
            raise GatewayResponseError()
        return self._search_response(response, query, frozenset(), match_query=match_query)

    async def cached_page(self, query: PageAdsQuery) -> SearchResponse | None:
        self.filters.validate(query, "page")
        response = await self._page(query, cache_only=True)
        if not self._has_cached_data(response):
            return None
        return self._search_response(response, query, frozenset())

    @staticmethod
    def _has_cached_data(response: dict[str, Any]) -> bool:
        if response.get("cache") == "miss" and response.get("data") is None:
            return False
        if response.get("cache") not in {"hit", "stale"}:
            raise GatewayResponseError()
        return True

    async def cached_details(self, query: AdDetailsQuery) -> AdDetailsResponse | None:
        self.filters.validate(query, "details")
        if query.page_id is None:
            raise PageContextRequiredError()
        response = await self._detail(query, cache_only=True)
        if not self._has_cached_data(response):
            return None
        return self._detail_response(response, query, query.page_id)

    async def get_page_ads(
        self,
        query: PageAdsQuery,
        *,
        pagination: PaginationState | None = None,
    ) -> SearchResponse:
        self.filters.validate(query, "page")
        seen = validate_pagination(query, pagination)
        # Pass all query fields including publisher_platforms to gateway
        response = await self._page(query)
        return self._search_response(response, query, seen)

    async def next_page(
        self,
        query: SearchQuery | PageAdsQuery,
        state: PaginationState,
    ) -> SearchResponse:
        if state.next_cursor is None:
            raise NoNextPageError()
        continued = query.model_copy(update={"cursor": state.next_cursor})
        if isinstance(continued, SearchQuery):
            return await self.search(continued, pagination=state)
        return await self.get_page_ads(continued, pagination=state)

    async def get_ad_details(self, query: AdDetailsQuery) -> AdDetailsResponse:
        self.filters.validate(query, "details")
        page_id = query.page_id
        if page_id is None and query.provider == "auto":
            page_id = next(
                (
                    stored_page_id
                    for (provider, library_id), stored_page_id in self._page_contexts.items()
                    if library_id == query.library_id
                ),
                None,
            )
        if page_id is None:
            page_id = self._page_contexts.get((query.provider, query.library_id))
        if page_id is None:
            raise PageContextRequiredError()

        response = await self._detail(query.model_copy(update={"page_id": page_id}), cache_only=False)
        return self._detail_response(response, query, page_id)

    async def _detail(self, query: AdDetailsQuery, *, cache_only: bool) -> dict[str, Any]:
        if self.routing is not None and self.routing.crawl is not None:
            result = await self.routing.crawl.fetch(query, self.gateway, cache_only=cache_only)
            if result is not None:
                return result
        return await self.gateway.get_ad_details(**query.model_dump(), cache_only=cache_only)

    def _detail_response(
        self, response: dict[str, Any], query: AdDetailsQuery, page_id: str,
    ) -> AdDetailsResponse:
        self._validate_provider(response, query.provider)
        if response.get("data") is None:
            raise AdNotFoundError()
        try:
            ad = NormalizedAd.model_validate(response["data"])
        except SchemaValidationError:
            raise GatewayResponseError() from None
        if (
            (query.provider != "auto" and ad.provider != query.provider)
            or ad.library_id != query.library_id
            or ad.page_id not in (None, page_id)
        ):
            raise GatewayResponseError()
        self._remember_page(ad.provider, ad)
        detail = AnalyzedAd.model_validate({**ad.model_dump(), "analytics": AdAnalytics()})
        return AdDetailsResponse.model_validate({**response, "data": detail})

    def _search_response(
        self,
        response: dict[str, Any],
        query: SearchQuery | PageAdsQuery,
        seen: frozenset[str],
        *, match_query: SearchQuery | None = None,
    ) -> SearchResponse:
        self._validate_provider(response, query.provider)
        try:
            page = GatewayAdsPage.model_validate(response["data"])
        except (KeyError, SchemaValidationError):
            raise GatewayResponseError() from None
        if response.get("provider") not in (None, page.provider):
            raise GatewayResponseError()
        if (query.provider != "auto" and page.provider != query.provider) or any(
            ad.provider != page.provider for ad in page.items
        ):
            raise GatewayResponseError()
        if len(page.items) > (100 if query.provider == "auto" else query.page_size):
            raise GatewayResponseError()
        has_next_page = page.has_more is not False and page.next_cursor is not None
        if has_next_page and page.next_cursor == query.cursor:
            raise GatewayResponseError()

        ads, library_ids = unique_ads(page.items, seen)
        # An upstream extra field cannot assert ToolNet calculation/evidence provenance.
        ads = [ad.model_copy(update={"analytics": AdAnalytics()}) for ad in ads]
        duplicate_count = page.duplicate_count + len(page.items) - len(ads)
        if isinstance(query, PageAdsQuery) and any(
            ad.page_id not in (None, query.page_id) for ad in ads
        ):
            raise GatewayResponseError()
        if isinstance(query, SearchQuery):
            submitted = match_query or query
            if submitted.exact_match:
                ads = [ad for ad in ads if matches_exact_phrase(ad, submitted.keyword)]
            items = rank_ads(ads, submitted.keyword, submitted.mode)
        else:
            items = [SearchAd.model_validate(ad.model_dump()) for ad in ads]

        for ad in items:
            self._remember_page(query.provider, ad)
        result = SearchResults.model_validate(
            {
                **page.model_dump(exclude={"items"}),
                "items": items,
                "count": len(items),
                "duplicate_count": duplicate_count,
                "has_next_page": has_next_page,
                "pagination": PaginationState(
                    query_fingerprint=query_fingerprint(query),
                    next_cursor=page.next_cursor if has_next_page else None,
                    seen_library_ids=library_ids,
                ),
            }
        )
        return SearchResponse.model_validate({**response, "data": result})

    @staticmethod
    def _validate_provider(response: dict[str, Any], requested: str) -> None:
        if requested != "auto" and response.get("provider") not in (None, requested):
            raise GatewayResponseError()

    def _remember_page(self, provider: str, ad: NormalizedAd) -> None:
        if ad.page_id is None:
            return
        key = (provider, ad.library_id)
        self._page_contexts[key] = ad.page_id
        self._page_contexts.move_to_end(key)
        if len(self._page_contexts) > self.MAX_PAGE_CONTEXTS:
            self._page_contexts.popitem(last=False)
