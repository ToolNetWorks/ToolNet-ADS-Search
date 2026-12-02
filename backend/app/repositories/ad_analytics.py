"""Bounded analytics persistence and current-evidence guards; no business calculations."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import String, and_, cast, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.models import (
    Advertisement,
    AdvertisementAnalytics,
    AdvertisementMetricEvidence,
    AdvertisementSource,
)
from backend.app.repositories.metric_evidence import metric_geography_policy
from backend.app.repositories.source_policy import (
    INVALID_PERMISSION_STATUSES,
    VALID_RETENTION_POLICIES,
)
from backend.app.schemas.metrics import MetricComparisonContext, metric_fingerprint


def _evidence_is_current(
    row: Any, *, evaluated_at: datetime, permitted_providers: frozenset[str] | None = None,
    provider_allowed_countries: Mapping[str, frozenset[str] | None] | None = None,
) -> Any:
    evidence = aliased(AdvertisementMetricEvidence)
    dependencies = func.jsonb_each_text(row.evidence_fingerprints).table_valued("key", "value")
    conditions = [
        cast(evidence.id, String) == dependencies.c.key,
        evidence.advertisement_id == row.advertisement_id,
        evidence.source_provider == row.source_provider,
        evidence.fingerprint == dependencies.c.value,
        evidence.observed_at <= evaluated_at,
        or_(evidence.expires_at.is_(None), evidence.expires_at > evaluated_at),
    ]
    if permitted_providers is not None and provider_allowed_countries is not None:
        conditions.append(metric_geography_policy(evidence,permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries))
    matching = exists(select(1).where(*conditions).correlate(dependencies, row))
    invalid_evidence = exists(select(1).select_from(dependencies).where(~matching).correlate(row))
    return ~invalid_evidence


def analytics_validity_predicate(
    row: Any, *, evaluated_at: datetime, benchmark_fingerprint: str,
    permitted_providers: frozenset[str], provider_allowed_countries: Mapping[str, frozenset[str] | None],
) -> Any:
    return and_(row.is_valid.is_(True), row.calculated_at <= evaluated_at,
        row.benchmark_fingerprint == benchmark_fingerprint,
        or_(row.expires_at.is_(None), row.expires_at > evaluated_at), _evidence_is_current(row, evaluated_at=evaluated_at,
            permitted_providers=permitted_providers,provider_allowed_countries=provider_allowed_countries),
        metric_geography_policy(row, permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries))


def analytics_payload_expression(
    *, context: MetricComparisonContext | None, evaluated_at: datetime, benchmark_fingerprint: str,
    permitted_providers: frozenset[str], provider_allowed_countries: Mapping[str, frozenset[str] | None],
) -> Any:
    row = aliased(AdvertisementAnalytics)
    statement = select(row.payload).where(row.advertisement_id == Advertisement.id,
        analytics_validity_predicate(row, evaluated_at=evaluated_at, benchmark_fingerprint=benchmark_fingerprint,
            permitted_providers=permitted_providers, provider_allowed_countries=provider_allowed_countries))
    if context is not None:
        statement = statement.where(row.context_key == metric_fingerprint(context.model_dump(mode="json")))
    # An absent query context selects one explicit stored context, never aggregates scopes.
    return statement.order_by(row.calculated_at.desc(), row.context_key, row.id).limit(1).correlate(Advertisement).scalar_subquery()


class AdAnalyticsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_batch(self, records: Sequence[dict[str, Any]]) -> int:
        if not records:
            return 0
        if len(records) > 500:
            raise ValueError("At most 500 analytics contexts per batch.")
        statement = pg_insert(AdvertisementAnalytics).values([{"id":uuid4(), **record} for record in records])
        identity = {"advertisement_id", "source_provider", "context_key"}
        result = await self.session.execute(statement.on_conflict_do_update(
            constraint="uq_advertisement_analytics_analytics_context",
            set_={name:getattr(statement.excluded, name) for name in records[0] if name not in identity},
            where=AdvertisementAnalytics.calculated_at <= statement.excluded.calculated_at,
        ).returning(AdvertisementAnalytics.id))
        await self.session.flush()
        return len(result.all())

    async def invalidate_batch(
        self, *, advertisement_ids: Sequence[UUID], source_provider: str,
    ) -> None:
        if not advertisement_ids:
            return
        if len(advertisement_ids) > 500:
            raise ValueError("At most 500 analytics advertisements per invalidation.")
        await self.session.execute(update(AdvertisementAnalytics).where(
            AdvertisementAnalytics.advertisement_id.in_(advertisement_ids),
            AdvertisementAnalytics.source_provider == source_provider,
        ).values(is_valid=False))

    async def invalidate_benchmarks(self, *, current_fingerprint: str, limit: int = 100) -> int:
        if not 1 <= limit <= 500:
            raise ValueError("Analytics invalidation limit must be 1..500.")
        row = AdvertisementAnalytics
        ids = select(row.id).where(row.is_valid.is_(True), row.benchmark_fingerprint != current_fingerprint).order_by(row.id).limit(limit)
        result = await self.session.execute(update(row).where(row.id.in_(ids)).values(is_valid=False).returning(row.id))
        return len(result.all())

    async def cleanup(
        self, *, evaluated_at: datetime, revoked_providers: frozenset[str] = frozenset(),
        limit: int = 100, dry_run: bool = True,
    ) -> tuple[int, bool]:
        if not 1 <= limit <= 500:
            raise ValueError("Analytics cleanup limit must be 1..500.")
        row = AdvertisementAnalytics
        source = aliased(AdvertisementSource)
        invalid_source = exists().where(source.advertisement_id == row.advertisement_id, or_(
            source.provider.in_(sorted(revoked_providers)),
            func.lower(source.permission_status).in_(INVALID_PERMISSION_STATUSES),
            ~source.retention_policy.in_(VALID_RETENTION_POLICIES),
            source.retention_expires_at <= evaluated_at,
            and_(source.retention_policy == "until_expiry", source.retention_expires_at.is_(None)),
        ))
        ids = list((await self.session.scalars(select(row.id).where(row.is_valid.is_(True), or_(
            row.expires_at <= evaluated_at, ~_evidence_is_current(row, evaluated_at=evaluated_at), invalid_source,
        )).order_by(row.id).limit(limit + 1))).all())
        if not dry_run and ids:
            await self.session.execute(update(row).where(row.id.in_(ids[:limit])).values(is_valid=False))
        return min(len(ids), limit), len(ids) > limit
