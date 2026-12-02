"""Persisted estimates, current evidence guards, and bounded metric retention."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.models import Advertisement, AdvertisementSource
from backend.app.models.estimation import (
    AdvertisementMetricEstimate,
    AdvertisementMetricEvidence,
)
from backend.app.repositories.ad_analytics import AdAnalyticsRepository
from backend.app.repositories.metric_evidence import metric_geography_policy
from backend.app.repositories.source_policy import (
    INVALID_PERMISSION_STATUSES,
    VALID_RETENTION_POLICIES,
    advertisement_source_policy_predicate,
)
from backend.app.schemas.metrics import MetricComparisonContext


@dataclass(frozen=True)
class MetricEstimateUpsert:
    advertisement_id: UUID
    context: MetricComparisonContext
    payload: dict[str, Any]
    evidence_id: UUID | None = None
    evidence_fingerprint: str | None = None


@dataclass(frozen=True)
class MetricRetentionCounts:
    evidence_deleted: int = 0
    estimates_invalidated: int = 0
    analytics_invalidated: int = 0
    has_more: bool = False


def estimate_validity_predicate(
    estimate: Any, *, permitted_providers: frozenset[str],
    provider_allowed_countries: Mapping[str, frozenset[str] | None], evaluated_at: datetime,
) -> Any:
    """Used by both detail reads and Search; stale evidence cannot leak a score."""

    evidence = aliased(AdvertisementMetricEvidence)
    return and_(
        estimate.is_valid.is_(True), estimate.estimation_status == "COMPUTED",
        estimate.calculated_at <= evaluated_at,
        estimate.expires_at > evaluated_at, estimate.benchmark_valid_until > evaluated_at,
        metric_geography_policy(estimate, permitted_providers=permitted_providers, provider_allowed_countries=provider_allowed_countries),
        exists().where(
            evidence.id == estimate.evidence_id, evidence.advertisement_id == estimate.advertisement_id,
            evidence.source_provider == estimate.source_provider, evidence.scope_key == estimate.scope_key,
            evidence.fingerprint == estimate.evidence_fingerprint, evidence.metric_name == "impressions",
            evidence.observed_at <= evaluated_at,
            or_(evidence.expires_at.is_(None), evidence.expires_at > evaluated_at),
        ).correlate(estimate),
    )


class EstimationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def authorized_ad_ids(
        self, *, context: MetricComparisonContext, advertisement_ids: Sequence[UUID] | None,
        limit: int, permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None], evaluated_at: datetime,
    ) -> list[UUID]:
        if not permitted_providers or advertisement_ids == []:
            return []
        if limit < 1 or limit > 500:
            raise ValueError("Estimation batches must contain 1..500 advertisements.")
        statement = select(Advertisement.id).where(
            advertisement_source_policy_predicate(permitted_providers=permitted_providers, provider_allowed_countries=provider_allowed_countries, evaluated_at=evaluated_at),
            exists().where(AdvertisementSource.advertisement_id == Advertisement.id, AdvertisementSource.provider == context.source_provider),
        )
        if advertisement_ids is not None:
            statement = statement.where(Advertisement.id.in_(advertisement_ids))
        return list((await self.session.scalars(statement.order_by(Advertisement.id).limit(limit))).all())

    async def upsert_batch(self, records: Sequence[MetricEstimateUpsert]) -> int:
        if not records:
            return 0
        if len(records) > 1000:
            raise ValueError("At most 1000 metric estimates per write.")
        values = []
        for record in records:
            payload, scope = record.payload, record.context.metric_scope
            values.append({
                "id": uuid4(), "advertisement_id": record.advertisement_id,
                "source_provider": record.context.source_provider, "metric_name": payload["metric_name"],
                "scope_key": scope.key, "currency": payload["currency"] or "",
                "geographic_scope": scope.geographic_scope, "period_start": scope.period_start, "period_end": scope.period_end,
                "formula_version": payload["formula_version"], "estimation_status": payload["estimation_status"],
                "lower_bound": Decimal(payload["lower_bound"]) if payload["lower_bound"] is not None else None,
                "upper_bound": Decimal(payload["upper_bound"]) if payload["upper_bound"] is not None else None,
                "evidence_id": record.evidence_id, "evidence_fingerprint": record.evidence_fingerprint,
                "benchmark_version": payload["benchmark_version"], "configuration_version": payload["configuration_version"],
                "benchmark_valid_until": datetime.fromisoformat(payload["benchmark"]["valid_until"]) if payload["benchmark"] else None,
                "expires_at": datetime.fromisoformat(payload["expires_at"]) if payload["expires_at"] else None,
                "calculated_at": datetime.fromisoformat(payload["calculated_at"]),
                "payload": payload, "is_valid": True, "invalidated_at": None, "invalidation_reason": None,
            })
        values.sort(key=lambda row: (str(row["advertisement_id"]), str(row["metric_name"])))
        statement = pg_insert(AdvertisementMetricEstimate).values(values)
        excluded = statement.excluded
        identity = {"id", "advertisement_id", "source_provider", "metric_name", "scope_key", "currency", "formula_version"}
        upsert = statement.on_conflict_do_update(
            constraint="uq_advertisement_metric_estimates_estimate_identity",
            set_={name: getattr(excluded, name) for name in values[0] if name not in identity},
            where=AdvertisementMetricEstimate.calculated_at <= excluded.calculated_at,
        ).returning(AdvertisementMetricEstimate.id)
        rows = (await self.session.execute(upsert)).all()
        await self.session.flush()
        return len(rows)

    async def load_authorized(
        self, *, advertisement_id: UUID, context: MetricComparisonContext,
        permitted_providers: frozenset[str], provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> list[dict[str, Any]]:
        row = AdvertisementMetricEstimate
        valid = estimate_validity_predicate(row, permitted_providers=permitted_providers, provider_allowed_countries=provider_allowed_countries, evaluated_at=evaluated_at)
        statement = select(row.payload).join(Advertisement, Advertisement.id == row.advertisement_id).where(
            row.advertisement_id == advertisement_id, row.scope_key == context.metric_scope.key,
            row.source_provider == context.source_provider,
            or_(and_(row.metric_name == "reach", row.currency == ""), and_(row.metric_name == "spend", row.currency == (context.currency or ""))),
            valid,
            advertisement_source_policy_predicate(permitted_providers=permitted_providers, provider_allowed_countries=provider_allowed_countries, evaluated_at=evaluated_at),
        ).order_by(row.metric_name)
        return list((await self.session.scalars(statement)).all())

    async def cleanup(
        self, *, evaluated_at: datetime, revoked_providers: frozenset[str] = frozenset(),
        limit: int = 100, dry_run: bool = True,
    ) -> MetricRetentionCounts:
        if not 1 <= limit <= 500:
            raise ValueError("Metric retention batch must contain 1..500 rows.")
        source = aliased(AdvertisementSource)
        bad_source = or_(
            source.provider.in_(sorted(revoked_providers)), func.lower(source.permission_status).in_(INVALID_PERMISSION_STATUSES),
            ~source.retention_policy.in_(VALID_RETENTION_POLICIES),
            source.retention_expires_at <= evaluated_at,
            and_(source.retention_policy == "until_expiry", source.retention_expires_at.is_(None)),
        )
        evidence = AdvertisementMetricEvidence
        bad_evidence = or_(
            evidence.expires_at <= evaluated_at,
            exists().where(source.advertisement_id == evidence.advertisement_id, source.provider == evidence.source_provider, bad_source),
        )
        evidence_ids = list((await self.session.scalars(select(evidence.id).where(bad_evidence).order_by(evidence.id).limit(limit + 1))).all())
        estimate = AdvertisementMetricEstimate
        stale = or_(
            estimate.expires_at <= evaluated_at, estimate.benchmark_valid_until <= evaluated_at,
            exists().where(source.advertisement_id == estimate.advertisement_id, bad_source),
            and_(estimate.estimation_status == "COMPUTED", ~exists().where(
                evidence.id == estimate.evidence_id, evidence.fingerprint == estimate.evidence_fingerprint,
            )),
        )
        estimate_ids = list((await self.session.scalars(select(estimate.id).where(estimate.is_valid.is_(True), stale).order_by(estimate.id).limit(limit + 1))).all())
        analytics_count, analytics_has_more = await AdAnalyticsRepository(self.session).cleanup(
            evaluated_at=evaluated_at, revoked_providers=revoked_providers, limit=limit, dry_run=dry_run)
        if not dry_run:
            if estimate_ids:
                await self.session.execute(update(estimate).where(estimate.id.in_(estimate_ids[:limit])).values(
                    is_valid=False, invalidated_at=evaluated_at, invalidation_reason="source_evidence_or_benchmark_invalid",
                ))
            if evidence_ids:
                await self.session.execute(delete(evidence).where(evidence.id.in_(evidence_ids[:limit])))
            await self.session.flush()
        return MetricRetentionCounts(
            evidence_deleted=min(len(evidence_ids), limit), estimates_invalidated=min(len(estimate_ids), limit),
            analytics_invalidated=analytics_count,
            has_more=len(evidence_ids) > limit or len(estimate_ids) > limit or analytics_has_more,
        )
