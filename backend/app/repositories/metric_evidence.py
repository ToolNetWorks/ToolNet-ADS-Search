"""Batched metric evidence writes and policy-scoped reads; never commits."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, func, literal, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Advertisement
from backend.app.models.estimation import AdvertisementMetricEvidence
from backend.app.repositories.source_policy import advertisement_source_policy_predicate
from backend.app.schemas.metrics import MetricComparisonContext, SourceMetric


@dataclass(frozen=True)
class MetricEvidenceUpsert:
    advertisement_id: UUID
    metric: SourceMetric
    expires_at: datetime | None = None


@dataclass(frozen=True)
class MetricEvidenceRow:
    id: UUID
    advertisement_id: UUID
    metric: SourceMetric
    expires_at: datetime | None


def metric_geography_policy(
    row: Any, *, permitted_providers: frozenset[str],
    provider_allowed_countries: Mapping[str, frozenset[str] | None],
) -> Any:
    """Country-limited grants cannot silently authorize a region/global metric."""

    clauses = []
    for provider in sorted(permitted_providers):
        countries = provider_allowed_countries.get(provider)
        if countries is None:
            clauses.append(row.source_provider == provider)
        elif countries:
            clauses.append(and_(row.source_provider == provider, row.geographic_scope.in_([f"country:{c}" for c in sorted(countries)])))
    return or_(*clauses) if clauses else literal(False)


class MetricEvidenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_batch(
        self, records: Sequence[MetricEvidenceUpsert], *, cache_replay: bool,
    ) -> set[tuple[UUID, str]]:
        if not records:
            return set()
        if len(records) > 6500:
            raise ValueError("Metric evidence batch exceeds 6500 rows.")
        ordered: dict[tuple[Any, ...], dict[str, Any]] = {}
        for record in records:
            metric = record.metric
            key = (record.advertisement_id, metric.source_provider, metric.metric_name, metric.metric_scope.key, metric.currency or "")
            values = {
                "id": uuid4(), "advertisement_id": record.advertisement_id,
                "source_provider": metric.source_provider, "metric_name": metric.metric_name,
                "metric_classification": metric.metric_classification,
                "scope_key": metric.metric_scope.key, "geographic_scope": metric.metric_scope.geographic_scope,
                "period_start": metric.metric_scope.period_start, "period_end": metric.metric_scope.period_end,
                "currency": metric.currency or "", "lower_bound": metric.lower_bound,
                "upper_bound": metric.upper_bound, "observed_at": metric.observed_at,
                "source_updated_at": metric.source_updated_at, "expires_at": record.expires_at,
                "fingerprint": metric.fingerprint, "payload": metric.model_dump(mode="json"),
            }
            previous = ordered.get(key)
            if previous is not None:
                previous_stamp = (previous["source_updated_at"] or previous["observed_at"], previous["observed_at"])
                stamp = (metric.source_updated_at or metric.observed_at, metric.observed_at)
                if stamp < previous_stamp:
                    continue
                if stamp == previous_stamp and previous["fingerprint"] != metric.fingerprint:
                    raise ValueError("Conflicting metric evidence has the same source revision.")
            ordered[key] = values
        values_list = [ordered[key] for key in sorted(ordered)]
        written: set[tuple[UUID, str]] = set()
        for offset in range(0, len(values_list), 1000):
            statement = pg_insert(AdvertisementMetricEvidence).values(values_list[offset:offset + 1000])
            excluded = statement.excluded
            current_stamp = tuple_(func.coalesce(AdvertisementMetricEvidence.source_updated_at, AdvertisementMetricEvidence.observed_at), AdvertisementMetricEvidence.observed_at)
            incoming_stamp = tuple_(func.coalesce(excluded.source_updated_at, excluded.observed_at), excluded.observed_at)
            upsert = statement.on_conflict_do_update(
                constraint="uq_advertisement_metric_evidence_metric_identity",
                set_={name: getattr(excluded, name) for name in (
                    "metric_classification", "lower_bound", "upper_bound", "observed_at", "source_updated_at", "expires_at", "fingerprint", "payload",
                )},
                where=and_(literal(not cache_replay), incoming_stamp > current_stamp, AdvertisementMetricEvidence.fingerprint != excluded.fingerprint),
            ).returning(AdvertisementMetricEvidence.advertisement_id, AdvertisementMetricEvidence.fingerprint)
            written.update((ad_id, fingerprint) for ad_id, fingerprint in await self.session.execute(upsert))
        await self.session.flush()
        return written

    async def load_authorized_batch(
        self, *, advertisement_ids: Sequence[UUID], context: MetricComparisonContext, permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None], evaluated_at: datetime,
    ) -> list[MetricEvidenceRow]:
        if not advertisement_ids or not permitted_providers:
            return []
        if len(advertisement_ids) > 500:
            raise ValueError("At most 500 advertisements per metric query.")
        return await self.load_authorized_contexts(requests=[(ad_id,context) for ad_id in advertisement_ids],
            permitted_providers=permitted_providers,provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at)

    async def load_authorized_contexts(
        self, *, requests: Sequence[tuple[UUID, MetricComparisonContext]], permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None], evaluated_at: datetime,
    ) -> list[MetricEvidenceRow]:
        if not requests or not permitted_providers:
            return []
        if len(requests) > 500:
            raise ValueError("At most 500 advertisement contexts per metric query.")
        identities = set()
        for ad_id,context in requests:
            scopes = {context.metric_scope.key,context.metric_scope.model_copy(update={"geographic_scope":"region:EU"}).key}
            for scope_key in scopes:
                for currency in {"",context.currency or ""}:
                    identities.add((ad_id,context.source_provider,scope_key,currency))
        evidence = AdvertisementMetricEvidence
        statement = select(evidence).join(Advertisement, Advertisement.id == evidence.advertisement_id).where(
            tuple_(evidence.advertisement_id,evidence.source_provider,evidence.scope_key,evidence.currency).in_(sorted(identities)),
            evidence.observed_at <= evaluated_at,
            or_(evidence.expires_at.is_(None), evidence.expires_at > evaluated_at),
            metric_geography_policy(evidence, permitted_providers=permitted_providers, provider_allowed_countries=provider_allowed_countries),
            advertisement_source_policy_predicate(permitted_providers=permitted_providers, provider_allowed_countries=provider_allowed_countries, evaluated_at=evaluated_at),
        ).order_by(evidence.advertisement_id, evidence.source_provider, evidence.metric_name, evidence.scope_key, evidence.currency).limit(len(requests) * 26)
        rows = (await self.session.scalars(statement)).all()
        return [MetricEvidenceRow(id=row.id, advertisement_id=row.advertisement_id, metric=SourceMetric.model_validate(row.payload), expires_at=row.expires_at) for row in rows]
