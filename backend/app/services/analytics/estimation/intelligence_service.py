"""Calculate only a bounded authorized batch inside the caller's transaction."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.repositories.ad_analytics import AdAnalyticsRepository
from backend.app.repositories.metric_evidence import (
    MetricEvidenceRepository,
    MetricEvidenceRow,
)
from backend.app.schemas.analytics import AdAnalytics
from backend.app.schemas.metrics import MetricComparisonContext, metric_fingerprint
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.intelligence import estimate_intelligence


async def refresh_analytics_context(
    session: AsyncSession, *, advertisement_ids: Sequence[UUID], context: MetricComparisonContext,
    benchmarks: BenchmarkRegistry, permitted_providers: frozenset[str],
    provider_allowed_countries: Mapping[str, frozenset[str] | None], evaluated_at: datetime,
    persist: bool = True,
) -> tuple[dict[UUID, AdAnalytics], int]:
    if not advertisement_ids:
        return {}, 0
    if len(advertisement_ids) > 500:
        raise ValueError("Analytics batches are restricted to 500 advertisements.")
    values, written = await refresh_analytics_contexts(session, requests=[(ad_id,context) for ad_id in advertisement_ids],
        benchmarks=benchmarks,permitted_providers=permitted_providers,
        provider_allowed_countries=provider_allowed_countries,evaluated_at=evaluated_at,persist=persist)
    return {ad_id:analytics for (ad_id,_),analytics in values.items()},written


async def refresh_analytics_contexts(
    session: AsyncSession, *, requests: Sequence[tuple[UUID,MetricComparisonContext]],
    benchmarks: BenchmarkRegistry, permitted_providers: frozenset[str],
    provider_allowed_countries: Mapping[str,frozenset[str] | None], evaluated_at: datetime, persist: bool = True,
) -> tuple[dict[tuple[UUID,str],AdAnalytics],int]:
    if not requests:
        return {},0
    if len(requests) > 500:
        raise ValueError("At most 500 automatic analytics contexts per batch.")
    evidence = await MetricEvidenceRepository(session).load_authorized_contexts(
        requests=requests, permitted_providers=permitted_providers,
        provider_allowed_countries=provider_allowed_countries, evaluated_at=evaluated_at)
    by_ad: dict[UUID, list[MetricEvidenceRow]] = defaultdict(list)
    for row in evidence:
        by_ad[row.advertisement_id].append(row)
    results: dict[tuple[UUID,str], AdAnalytics] = {}
    records = []
    unique_requests = dict.fromkeys(requests)
    for ad_id,context in unique_requests:
        allowed_scopes = {context.metric_scope.key,context.metric_scope.model_copy(update={"geographic_scope":"region:EU"}).key}
        rows = [row for row in by_ad[ad_id] if row.metric.source_provider == context.source_provider
            and row.metric.metric_scope.key in allowed_scopes and (row.metric.currency is None or row.metric.currency == context.currency)]
        if not rows:
            continue
        expiries = [row.expires_at for row in rows if row.expires_at is not None]
        analytics = estimate_intelligence(source_metrics=[row.metric for row in rows], context=context,
            benchmarks=benchmarks, calculated_at=evaluated_at,
            retention_expires_at=min(expiries) if expiries else None)
        context_key = metric_fingerprint(context.model_dump(mode="json"))
        results[(ad_id,context_key)] = analytics
        records.append({"advertisement_id":ad_id, "source_provider":context.source_provider,
            "context_key":context_key, "scope_key":context.metric_scope.key,
            "geographic_scope":context.metric_scope.geographic_scope, "benchmark_fingerprint":benchmarks.fingerprint,
            "evidence_fingerprints":{str(row.id):row.metric.fingerprint for row in rows},
            "calculated_at":evaluated_at, "expires_at":analytics.expires_at, "is_valid":True,
            "payload":analytics.model_dump(mode="json")})
    persisted = await AdAnalyticsRepository(session).upsert_batch(records) if persist else 0
    return results, persisted
