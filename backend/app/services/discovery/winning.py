"""Winning Product Discovery from verified product evidence and observed local ads."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.models import Advertisement, AdvertisementSource
from backend.app.repositories.source_policy import (
    advertisement_source_policy_predicate,
    valid_source_row_predicate,
)
from backend.app.repositories.winning_products import WinningProductRepository
from backend.app.schemas.analytics import AdAnalytics
from backend.app.schemas.metrics import metric_fingerprint
from backend.app.services.matching.schemas import MatchCandidate, ProductProfile
from backend.app.services.matching.service import ProductMatchingService
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import LocalSearchAd, LocalSearchQuery

WINNING_PRODUCT_ALGORITHM_VERSION = "winning-product-v1.0"


class ProductRankingReason(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    code: str
    detail: str


class WinningProduct(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    product_group_id: str
    product_name: str | None = None
    profile: ProductProfile
    representative_ads: list[LocalSearchAd] = Field(default_factory=list)
    observed_ads: int = Field(ge=0)
    active_ads: int = Field(ge=0)
    new_ads_5d: int = Field(ge=0)
    distinct_fanpages: int = Field(ge=0)
    related_verified_domains: int = Field(ge=0)
    duplicate_statistics: dict[str, int | None] = Field(default_factory=dict)
    burst_index: float | None = Field(default=None, ge=0, le=100)
    scaling_score: float | None = Field(default=None, ge=0, le=100)
    first_seen_at: datetime
    last_seen_at: datetime
    analytics: AdAnalytics = Field(default_factory=AdAnalytics)
    growth_history: dict[str, Any] = Field(default_factory=dict)
    ranking_reasons: tuple[ProductRankingReason, ...] = ()
    data_coverage: Literal["verified", "partial", "insufficient_data"]
    algorithm_version: str = WINNING_PRODUCT_ALGORITHM_VERSION
    disclaimer: str = "WIN is an observed signal, not proof of sales, orders, profit, ROAS, or campaign budget."


class WinningProductPage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    items: list[WinningProduct]
    returned_count: int = Field(ge=0)
    has_more: bool = False
    next_cursor: str | None = None
    data_source: Literal["local"] = "local"
    tab: str = "winning_products"
    coverage_reason: str = (
        "Groups explicitly verified evidence within the current authorized Local Search page; "
        "a product group may recur on a later ad page."
    )


def product_group_key(profile: ProductProfile) -> str | None:
    """Return a key only when explicit attributes can identify a product family."""
    identity: tuple[str, ...] | None = None
    if profile.brand and profile.model:
        identity = ("brand_model", profile.brand, profile.model)
    if identity is None:
        return None
    match = ProductMatchingService().match(profile, [MatchCandidate(
        provider="verified_product_evidence", library_id="candidate", profile=profile)]).items
    if not match or match[0].classification != "SAME_PRODUCT_CANDIDATE":
        return None
    return metric_fingerprint(identity)


class WinningProductService:
    """Read-only local product grouping; persistence/evidence writes remain caller-owned."""

    def __init__(self, *, local_search_service: LocalSearchService,
        session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]] | None = None,
        clock: Callable[[], datetime] | None = None) -> None:
        self.local_search_service = local_search_service
        self._session_factory = session_factory or local_search_service._session_factory
        self._clock = clock or (lambda: datetime.now(UTC))

    async def record_verified_profile(self, *, advertisement_id: UUID, source_provider: str,
        profile: ProductProfile, verification_reference: str, verified: bool,
        expires_at: datetime | None = None) -> str:
        """Persist caller-verified attributes only when the current source grant permits use."""
        if not verified or not verification_reference.strip() or profile.evidence_reference is None:
            raise ValueError("Explicit verified product evidence and a source reference are required.")
        product_key = product_group_key(profile)
        if product_key is None:
            raise ValueError("Insufficient verified product attributes to establish a group.")
        if source_provider not in self.local_search_service.policy_registry.storable_providers():
            raise ValueError("The source is not currently permitted for product evidence storage.")
        now = self._clock().astimezone(UTC)
        if expires_at is not None and expires_at <= now:
            raise ValueError("Product evidence expiry must be in the future.")
        async with self._session_factory() as session:
            source = aliased(AdvertisementSource)
            authorized = await session.scalar(select(Advertisement.id).where(
                Advertisement.id == advertisement_id,
                select(source.id).where(source.advertisement_id == Advertisement.id,
                    source.provider == source_provider,
                    valid_source_row_predicate(permitted_providers=self.local_search_service.policy_registry.storable_providers(),
                        evaluated_at=now,
                        provider_allowed_countries=self.local_search_service.policy_registry.allowed_countries_by_provider(),
                        source_model=source, ad_model=Advertisement)).exists(),
                advertisement_source_policy_predicate(
                    permitted_providers=self.local_search_service.policy_registry.storable_providers(),
                    evaluated_at=now,
                    provider_allowed_countries=self.local_search_service.policy_registry.allowed_countries_by_provider(),
                ),
            ).limit(1))
            if authorized is None:
                raise ValueError("Product evidence requires an authorized stored advertisement.")
            await WinningProductRepository(session).upsert_verified_profile(
                advertisement_id=advertisement_id, source_provider=source_provider,
                product_key=product_key, evidence_reference=verification_reference,
                profile=profile.model_dump(mode="json"), algorithm_version=WINNING_PRODUCT_ALGORITHM_VERSION,
                observed_at=now, expires_at=expires_at)
        return product_key

    async def discover(self, query: LocalSearchQuery | None = None, *, limit: int = 50) -> WinningProductPage:
        if not 1 <= limit <= 100:
            raise ValueError("Winning product limit must be between 1 and 100.")
        request = query or LocalSearchQuery()
        now = self._clock().astimezone(UTC)
        local_page = await self.local_search_service.search(request, execution_mode="local_only")
        candidate_library_ids = tuple(ad.library_id for ad in local_page.items)
        if not candidate_library_ids:
            return WinningProductPage(items=[], returned_count=0, has_more=local_page.has_more,
                next_cursor=local_page.next_cursor)
        async with self._session_factory() as session:
            rows = await WinningProductRepository(session).list_products(
                permitted_providers=self.local_search_service.policy_registry.storable_providers(),
                provider_allowed_countries=self.local_search_service.policy_registry.allowed_countries_by_provider(),
                evaluated_at=now, cutoff_date=now.date() - timedelta(days=4),
                candidate_library_ids=candidate_library_ids, limit=limit,
            )
        if not rows:
            return WinningProductPage(items=[], returned_count=0, has_more=local_page.has_more,
                next_cursor=local_page.next_cursor)
        ads_by_library = {ad.library_id: ad for ad in local_page.items}
        products = []
        for row in rows:
            ads = [ads_by_library[library_id] for library_id in row.library_ids if library_id in ads_by_library]
            if not ads:
                continue
            if not row.profiles:
                continue
            profile = ProductProfile.model_validate(min(row.profiles, key=lambda value: str(sorted(value.items()))))
            if profile.evidence_reference is None:
                profile = profile.model_copy(update={"evidence_reference": row.evidence_references[0] if row.evidence_references else None})
            products.append(self._build_product(row.product_key, ads, profile, now, row))
        products.sort(key=lambda item: (item.scaling_score is None,
            -item.scaling_score if item.scaling_score is not None else 0,
            item.burst_index is None, -item.burst_index if item.burst_index is not None else 0,
            -item.observed_ads, item.product_group_id))
        return WinningProductPage(items=products[:limit], returned_count=min(limit, len(products)),
            has_more=local_page.has_more, next_cursor=local_page.next_cursor)

    def _build_product(self, key: str, ads: Sequence[LocalSearchAd], profile: ProductProfile, now: datetime, row: Any) -> WinningProduct:
        active = row.active_ads
        new_ads = row.new_ads_5d
        analytics = next((ad.analytics for ad in ads if ad.analytics.data_quality != "INSUFFICIENT_DATA"), AdAnalytics())
        burst = max((ad.burst_index for ad in ads if ad.burst_index is not None), default=None)
        scaling = max((ad.scaling_score for ad in ads if ad.scaling_score is not None), default=None)
        reasons = [ProductRankingReason(code="verified_product_attributes", detail="Explicit product evidence identifies the group.")]
        if len(ads) > 1:
            reasons.append(ProductRankingReason(code="multiple_observed_ads", detail=f"{len(ads)} authorized advertisements observed."))
        if burst is not None:
            reasons.append(ProductRankingReason(code="valid_burst_index", detail="Uses persisted valid 7-day Burst Index evidence."))
        if scaling is not None:
            reasons.append(ProductRankingReason(code="valid_scaling_score", detail="Uses persisted valid Scaling Score evidence."))
        return WinningProduct(product_group_id=key, product_name=profile.name, profile=profile,
            representative_ads=list(ads[:5]), observed_ads=row.observed_ads, active_ads=active, new_ads_5d=new_ads,
            distinct_fanpages=row.distinct_fanpages, related_verified_domains=row.distinct_domains,
            duplicate_statistics={"exact_or_near_duplicate_ads": row.duplicate_ads, "similar_creatives": row.similar_creatives},
            burst_index=row.max_burst_index if row.max_burst_index is not None else burst,
            scaling_score=row.max_scaling_score if row.max_scaling_score is not None else scaling,
            first_seen_at=row.first_seen_at, last_seen_at=row.last_seen_at,
            analytics=analytics, ranking_reasons=tuple(reasons),
            growth_history={"points": list(row.growth_history), "window_days": 7,
                "baseline_days": 7, "interpolated": False,
                "current_observed_days": sum(point["snapshot_date"] >= now.date() - timedelta(days=6) for point in row.growth_history),
                "baseline_observed_days": sum(now.date() - timedelta(days=13) <= point["snapshot_date"] < now.date() - timedelta(days=6) for point in row.growth_history)},
            data_coverage="verified" if len(row.growth_history) >= 5 else "partial" if row.growth_history else "insufficient_data")
