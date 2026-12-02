"""Bounded, source-authorized estimation on caller-provided metric evidence."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.estimation import (
    EstimationRepository,
    MetricEstimateUpsert,
)
from backend.app.repositories.history import HistoryRepository
from backend.app.repositories.metric_evidence import (
    MetricEvidenceRepository,
    MetricEvidenceRow,
)
from backend.app.schemas.analytics import AdAnalytics
from backend.app.schemas.metrics import MetricComparisonContext
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.calculator import estimate_metric
from backend.app.services.analytics.estimation.schemas import (
    AdvertisementEstimationResult,
    BatchEstimationResult,
    MetricEstimationResult,
)
from backend.app.services.analytics.exceptions import (
    EstimationTargetNotFoundError,
    InvalidEstimationQueryError,
)
from backend.app.services.collector.policy import SourcePolicyRegistry

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class AdEstimationService:
    def __init__(
        self, *, settings: Settings | None = None, policy_registry: SourcePolicyRegistry | None = None,
        benchmarks: BenchmarkRegistry | None = None, session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self.benchmarks = benchmarks or BenchmarkRegistry()
        self._session_factory = session_factory or session_transaction
        self._clock = clock or (lambda: datetime.now(UTC))

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise InvalidEstimationQueryError()
        return now.astimezone(UTC)

    async def estimate_intelligence_batch(
        self, *, context: MetricComparisonContext, advertisement_ids: Sequence[UUID], persist: bool = True,
    ) -> dict[UUID, AdAnalytics]:
        """Explicit bounded refresh for a new benchmark version; never called by search."""
        if len(advertisement_ids) > 500:
            raise InvalidEstimationQueryError()
        permitted = self.policy_registry.storable_providers()
        if not advertisement_ids or context.source_provider not in permitted:
            return {}
        from backend.app.services.analytics.estimation.intelligence_service import (
            refresh_analytics_context,
        )
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    results, _ = await refresh_analytics_context(session, advertisement_ids=advertisement_ids,
                        context=context, benchmarks=self.benchmarks, permitted_providers=permitted,
                        provider_allowed_countries=self.policy_registry.allowed_countries_by_provider(),
                        evaluated_at=self._now(), persist=persist)
                    return results
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

    async def estimate_advertisement_batch(
        self, *, context: MetricComparisonContext, advertisement_ids: Sequence[UUID] | None = None,
        limit: int = 100, persist: bool = True,
    ) -> BatchEstimationResult:
        if not 1 <= limit <= 500 or (advertisement_ids is not None and len(advertisement_ids) > 500):
            raise InvalidEstimationQueryError()
        permitted = self.policy_registry.storable_providers()
        if context.source_provider not in permitted:
            return BatchEstimationResult()
        now = self._now()
        countries = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = EstimationRepository(session)
                    ad_ids = await repo.authorized_ad_ids(
                        context=context, advertisement_ids=advertisement_ids, limit=limit,
                        permitted_providers=permitted, provider_allowed_countries=countries, evaluated_at=now,
                    )
                    evidence = await MetricEvidenceRepository(session).load_authorized_batch(
                        advertisement_ids=ad_ids, context=context, permitted_providers=permitted,
                        provider_allowed_countries=countries, evaluated_at=now,
                    )
                    by_ad: dict[UUID, list[MetricEvidenceRow]] = defaultdict(list)
                    for row in evidence:
                        by_ad[row.advertisement_id].append(row)
                    results = []
                    upserts: list[MetricEstimateUpsert] = []
                    metric_names: tuple[Literal["spend", "reach"], ...] = ("spend", "reach")
                    for ad_id in ad_ids:
                        source_rows = by_ad[ad_id]
                        impressions = next((row for row in source_rows if (
                            row.metric.metric_name == "impressions" and row.metric.metric_scope == context.metric_scope
                            and row.metric.source_provider == context.source_provider
                        )), None)
                        estimates = tuple(estimate_metric(
                            metric_name=name, impressions=impressions.metric if impressions else None,
                            context=context, benchmarks=self.benchmarks, calculated_at=now,
                            retention_expires_at=impressions.expires_at if impressions else None,
                        ) for name in metric_names)
                        results.append(AdvertisementEstimationResult(
                            advertisement_id=ad_id, comparison_context=context,
                            source_metrics=tuple(row.metric for row in source_rows), estimates=estimates,
                        ))
                        upserts.extend(MetricEstimateUpsert(
                            advertisement_id=ad_id, context=context, payload=result.model_dump(mode="json"),
                            evidence_id=impressions.id if impressions else None,
                            evidence_fingerprint=impressions.metric.fingerprint if impressions else None,
                        ) for result in estimates)
                    persisted = await repo.upsert_batch(upserts) if persist else 0
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None
        return BatchEstimationResult(
            results=tuple(results), evaluated_count=len(results),
            computed_count=sum(item.estimation_status == "COMPUTED" for result in results for item in result.estimates),
            persisted_count=persisted,
        )

    async def get_advertisement_estimation(
        self, *, advertisement_id: UUID, context: MetricComparisonContext,
    ) -> AdvertisementEstimationResult:
        now = self._now()
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise EstimationTargetNotFoundError()
        countries = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    baseline = await HistoryRepository(session).get_authorized_ad_baseline(
                        advertisement_id=advertisement_id, permitted_providers=permitted,
                        provider_allowed_countries=countries, evaluated_at=now,
                    )
                    if baseline is None:
                        raise EstimationTargetNotFoundError()
                    evidence = await MetricEvidenceRepository(session).load_authorized_batch(
                        advertisement_ids=[advertisement_id], context=context, permitted_providers=permitted,
                        provider_allowed_countries=countries, evaluated_at=now,
                    )
                    payloads = await EstimationRepository(session).load_authorized(
                        advertisement_id=advertisement_id, context=context, permitted_providers=permitted,
                        provider_allowed_countries=countries, evaluated_at=now,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None
        return AdvertisementEstimationResult(
            advertisement_id=advertisement_id, comparison_context=context,
            source_metrics=tuple(row.metric for row in evidence),
            estimates=tuple(MetricEstimationResult.model_validate(payload) for payload in payloads),
        )
