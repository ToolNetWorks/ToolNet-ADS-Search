from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from backend.app.schemas.search import SearchQuery
from backend.app.services.search.exceptions import (
    UnsupportedFilterError,
    UnsupportedProviderError,
)
from backend.app.services.search.schemas import AdDetailsQuery, PageAdsQuery

Operation = Literal["search", "page", "details"]


@dataclass(frozen=True)
class ProviderCapabilities:
    """Explicit local contract. Unknown providers must be configured first."""

    operations: frozenset[Operation]
    filters: frozenset[str]
    max_page_size: int
    active_statuses: frozenset[str] = frozenset({"all", "active", "inactive"})
    media_types: frozenset[str] = frozenset({"all", "image", "video"})
    countries: frozenset[str] | None = None
    operation_filters: Mapping[Operation, frozenset[str]] = field(default_factory=dict)


# Provider capabilities verified against ADS API gateway contracts.
# publisher_platforms filter support varies by provider:
# - meta_official: supports publisher_platforms (verified Graph API filter)
# - serpapi: supports publisher_platforms (existing multi-platform support)
# - toolzerhub: does NOT support publisher_platforms (rejects with FILTER_NOT_SUPPORTED)
# - rapidapi: supports publisher_platforms ONLY if endpoint config maps it
TOOLZERHUB_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page", "details"}),
    filters=frozenset(
        {
            "country",
            "active_status",
            "media_type",
            "exact_match",
            "page_size",
            "cursor",
        }
    ),
    max_page_size=10,
)

META_OFFICIAL_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page", "details"}),
    filters=frozenset(
        {
            "country",
            "active_status",
            "media_type",
            "exact_match",
            "page_size",
            "cursor",
            "publisher_platforms",
            "ad_type",
        }
    ),
    max_page_size=100,
)

SERPAPI_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page"}),
    filters=frozenset(
        {
            "country",
            "active_status",
            "media_type",
            "exact_match",
            "page_size",
            "cursor",
            "publisher_platforms",
            "page_id",
            "ad_type",
            "content_languages",
            "start_date",
            "end_date",
            "sort_by",
        }
    ),
    max_page_size=30,
)

RAPIDAPI_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page"}),
    filters=frozenset(
        {
            "country",
            "active_status",
            "media_type",
            "page_size",
            "cursor",
        }
    ),
    max_page_size=100,
)


# Gateway auto routing resolves upstream capabilities; this is the Gateway contract,
# not a local provider-routing policy.
GATEWAY_AUTO_CAPABILITIES = ProviderCapabilities(
    operations=frozenset({"search", "page", "details"}),
    filters=frozenset({"country", "active_status", "media_type", "exact_match", "page_size", "cursor", "publisher_platforms"}),
    max_page_size=10,
    operation_filters={
        "details": frozenset({"country"}),
        "page": frozenset({"country", "active_status", "media_type", "page_size", "cursor", "publisher_platforms"}),
    },
)


DEFAULT_PROVIDER_CAPABILITIES = {
    "auto": GATEWAY_AUTO_CAPABILITIES,
    "toolzerhub": TOOLZERHUB_CAPABILITIES,
    "meta_official": META_OFFICIAL_CAPABILITIES,
    "serpapi": SERPAPI_CAPABILITIES,
    "rapidapi": RAPIDAPI_CAPABILITIES,
    "crawl_ads": GATEWAY_AUTO_CAPABILITIES,
}


class FilterValidator:
    def __init__(
        self,
        providers: Mapping[str, ProviderCapabilities] | None = None,
    ) -> None:
        self._providers = dict(
            DEFAULT_PROVIDER_CAPABILITIES if providers is None else providers
        )

    def capabilities(self, provider: str) -> ProviderCapabilities:
        profile = self._providers.get(provider)
        if profile is None:
            raise UnsupportedProviderError()
        return profile

    def validate(
        self,
        query: SearchQuery | PageAdsQuery | AdDetailsQuery,
        operation: Operation,
    ) -> None:
        profile = self.capabilities(query.provider)
        if operation not in profile.operations:
            raise UnsupportedFilterError("operation")

        supported = profile.operation_filters.get(operation, profile.filters)
        values = query.model_dump(
            exclude={"keyword", "mode", "provider", "page_id", "library_id"}
        )
        for name, value in values.items():
            if value is None or (name == "exact_match" and value is False):
                continue
            if name not in supported:
                raise UnsupportedFilterError(name)

        if profile.countries is not None and query.country not in profile.countries:
            raise UnsupportedFilterError("country")
        if isinstance(query, AdDetailsQuery):
            return
        if query.page_size > profile.max_page_size:
            raise UnsupportedFilterError("page_size")
        if query.active_status not in profile.active_statuses:
            raise UnsupportedFilterError("active_status")
        if query.media_type not in profile.media_types:
            raise UnsupportedFilterError("media_type")
