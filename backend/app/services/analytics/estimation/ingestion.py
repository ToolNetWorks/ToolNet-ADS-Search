"""Collector-compatible evidence ingestion in its existing caller transaction."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.repositories.metric_evidence import (
    MetricEvidenceRepository,
    MetricEvidenceUpsert,
)
from backend.app.schemas.metrics import AdMetricEvidence
from backend.app.services.analytics.estimation.normalization import (
    normalize_metric_evidence,
)
from backend.app.services.collector.policy import SourceStoragePolicy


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
