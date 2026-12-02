"""Collector-compatible evidence ingestion in its existing caller transaction."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.repositories.ad_analytics import AdAnalyticsRepository
from backend.app.repositories.metric_evidence import (
    MetricEvidenceRepository,
    MetricEvidenceUpsert,
)
from backend.app.schemas.metrics import AdMetricEvidence, MetricComparisonContext
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.intelligence_service import (
    refresh_analytics_contexts,
)
from backend.app.services.analytics.estimation.normalization import (
    normalize_metric_evidence,
)
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)


async def ingest_metric_evidence_batch(
    session: AsyncSession, *, records: Sequence[tuple[UUID, AdMetricEvidence]],
    policy: SourceStoragePolicy, retention_expires_at: datetime | None,
) -> int:
    if not records or not policy.allow_observations:
        return 0
    if policy.storage_right != "storable":
        raise ValueError("Metric evidence requires storage permission.")
    upserts = []
    for ad_id, evidence in records:
        if evidence.source_provider != policy.provider:
            raise ValueError("Metric evidence provider does not match source policy.")
        for metric in normalize_metric_evidence(evidence):
            if policy.allowed_countries is not None and metric.metric_scope.geographic_scope not in {
                f"country:{country}" for country in policy.allowed_countries
            }:
                continue
            upserts.append(MetricEvidenceUpsert(advertisement_id=ad_id, metric=metric, expires_at=retention_expires_at))
    return await MetricEvidenceRepository(session).upsert_batch(upserts)


async def refresh_ingested_analytics(
    session: AsyncSession, *, records: Sequence[tuple[UUID, AdMetricEvidence]],
    policy_registry: SourcePolicyRegistry, benchmarks: BenchmarkRegistry, evaluated_at: datetime,
) -> int:
    if not records:
        return 0
    if len(records) > 500:
        raise ValueError("At most 500 evidence bundles per automatic analytics batch.")
    contexts: dict[MetricComparisonContext, set[UUID]] = {}
    providers: dict[str, set[UUID]] = {}
    for ad_id, bundle in records:
        providers.setdefault(bundle.source_provider, set()).add(ad_id)
        if not bundle.metric_scope.is_comparable:
            continue
        context = MetricComparisonContext(source_provider=bundle.source_provider,
            metric_scope=bundle.metric_scope, currency=bundle.currency)
        contexts.setdefault(context, set()).add(ad_id)
    repository = AdAnalyticsRepository(session)
    for provider, ad_ids in providers.items():
        await repository.invalidate_batch(advertisement_ids=sorted(ad_ids), source_provider=provider)
    requests = [(ad_id,context) for context,ad_ids in contexts.items() for ad_id in sorted(ad_ids)]
    _,written = await refresh_analytics_contexts(session,requests=requests,
        benchmarks=benchmarks,permitted_providers=policy_registry.storable_providers(),
        provider_allowed_countries=policy_registry.allowed_countries_by_provider(),evaluated_at=evaluated_at)
    return written
