"""Batched data retention inspection and fail-closed cleanup service."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.retention import RetentionRepository
from backend.app.services.collector.exceptions import (
    CollectorInputError,
    RetentionDisabledError,
)
from backend.app.services.collector.policy import SourcePolicyRegistry

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RetentionCleanupRequest(BaseModel):
    """Bounded retention cleanup or dry-run inspection parameters."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    dry_run: bool = True
    batch_size: int | None = Field(default=None, ge=1, le=500)
    job_retention_hours: int | None = Field(default=None, ge=1, le=8760)
    revoked_providers: frozenset[str] = frozenset()
    enforce_registry_revocations: bool = False


class RetentionReport(BaseModel):
    """Auditable counts of records affected or queued for retention cleanup."""

    model_config = ConfigDict(frozen=True)

    dry_run: bool
    executed_at: datetime
    job_completed_before: datetime
    batch_size: int = Field(ge=1)
    ads_deleted: int = Field(ge=0)
    mixed_source_ads_quarantined: int = Field(ge=0)
    mixed_source_ads_rebuilt: int = Field(default=0, ge=0)
    expired_sources_deleted: int = Field(default=0, ge=0)
    sources_quarantined: int = Field(ge=0)
    creatives_deleted: int = Field(ge=0)
    creative_urls_cleared: int = Field(ge=0)
    observations_deleted: int = Field(ge=0)
    snapshots_deleted: int = Field(default=0, ge=0)
    scores_invalidated: int = Field(default=0, ge=0)
    metric_evidence_deleted: int = Field(default=0, ge=0)
    estimates_invalidated: int = Field(default=0, ge=0)
    analytics_invalidated: int = Field(default=0, ge=0)
    fanpages_deleted: int = Field(ge=0)
    jobs_deleted: int = Field(ge=0)
    has_more_work: bool = False
    field_level_provenance_available: bool = False
    provenance_note: str = (
        "Mixed ads with complete owned storage records are rebuilt from surviving sources. "
        "Legacy ads without those records remain fail-closed quarantined."
    )


class RetentionService:
    """Enforce retention expirations, revoked sources, temporary URLs, and job logs."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now

    async def run_cleanup(
        self, request: RetentionCleanupRequest | None = None
    ) -> RetentionReport:
        """Inspect (`dry_run=True`) or delete one bounded batch of expired data."""

        req = request or RetentionCleanupRequest()
        if not req.dry_run and not self.settings.ads_retention_cleanup_enabled:
            raise RetentionDisabledError()

        batch_size = req.batch_size or self.settings.ads_retention_batch_size
        if batch_size < 1 or batch_size > self.settings.ads_retention_batch_size:
            raise CollectorInputError()

        job_hours = req.job_retention_hours or self.settings.job_retention_hours
        now_utc = self._clock().astimezone(UTC)
        job_cutoff = now_utc - timedelta(hours=job_hours)

        revoked = {
            item.strip().casefold() for item in req.revoked_providers if item.strip()
        }
        if req.enforce_registry_revocations:
            storable = self.policy_registry.storable_providers()
            for provider in self.policy_registry._policies:
                if provider not in storable:
                    revoked.add(provider)

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    counts = await RetentionRepository(session).execute_batch(
                        evaluated_at=now_utc,
                        job_completed_before=job_cutoff,
                        batch_size=batch_size,
                        revoked_providers=frozenset(revoked),
                        dry_run=req.dry_run,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        return RetentionReport(
            dry_run=req.dry_run,
            executed_at=now_utc,
            job_completed_before=job_cutoff,
            batch_size=batch_size,
            ads_deleted=counts.ads_deleted,
            mixed_source_ads_quarantined=counts.mixed_source_ads_quarantined,
            mixed_source_ads_rebuilt=counts.mixed_source_ads_rebuilt,
            expired_sources_deleted=counts.expired_sources_deleted,
            sources_quarantined=counts.sources_quarantined,
            creatives_deleted=counts.creatives_deleted,
            creative_urls_cleared=counts.creative_urls_cleared,
            observations_deleted=counts.observations_deleted,
            snapshots_deleted=counts.snapshots_deleted,
            scores_invalidated=counts.scores_invalidated,
            metric_evidence_deleted=counts.metric_evidence_deleted,
            estimates_invalidated=counts.estimates_invalidated,
            analytics_invalidated=counts.analytics_invalidated,
            fanpages_deleted=counts.fanpages_deleted,
            jobs_deleted=counts.jobs_deleted,
            has_more_work=counts.has_more_work,
        )
