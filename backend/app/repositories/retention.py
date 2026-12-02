"""Batched retention inspection and cleanup queries for expired/revoked data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, delete, exists, func, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from backend.app.models import (
    AdTrackingSnapshot,
    Advertisement,
    AdvertisementObservation,
    AdvertisementSource,
    Creative,
    CreativeGroupMember,
    CreativeGroupSnapshotMember,
    CreativeGroupSnapshotRecord,
    Fanpage,
    FanpageTrackingSnapshot,
)
from backend.app.repositories.duplicates import DuplicateRepository
from backend.app.repositories.estimation import EstimationRepository
from backend.app.repositories.ingestion import CollectorJobRepository
from backend.app.repositories.scoring import ScoringRepository
from backend.app.repositories.source_policy import (
    INVALID_PERMISSION_STATUSES,
    VALID_RETENTION_POLICIES,
)


@dataclass(frozen=True)
class RetentionExecutionCounts:
    ads_deleted: int = 0
    mixed_source_ads_quarantined: int = 0
    sources_quarantined: int = 0
    creatives_deleted: int = 0
    creative_urls_cleared: int = 0
    observations_deleted: int = 0
    snapshots_deleted: int = 0
    scores_invalidated: int = 0
    metric_evidence_deleted: int = 0
    estimates_invalidated: int = 0
    analytics_invalidated: int = 0
    fanpages_deleted: int = 0
    jobs_deleted: int = 0
    has_more_work: bool = False


class RetentionRepository:
    """Bounded batch cleanup preserving valid ads and fail-closing mixed provenance."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def execute_batch(
        self,
        *,
        evaluated_at: datetime,
        job_completed_before: datetime,
        batch_size: int,
        revoked_providers: frozenset[str] = frozenset(),
        dry_run: bool = True,
    ) -> RetentionExecutionCounts:
        """Inspect or delete one bounded batch of expired/revoked data."""

        if batch_size < 1:
            raise ValueError("batch_size must be at least 1.")

        bad_source_pred = _bad_source_predicate(
            AdvertisementSource,
            evaluated_at=evaluated_at,
            revoked_providers=revoked_providers,
        )
        valid_source_pred = ~bad_source_pred

        # 1. Ads with NO remaining valid source -> bounded cascade deletion.
        purgeable_ad_ids = list(
            (
                await self.session.scalars(
                    select(Advertisement.id)
                    .where(
                        exists().where(
                            AdvertisementSource.advertisement_id == Advertisement.id,
                            bad_source_pred,
                        ),
                        ~exists().where(
                            AdvertisementSource.advertisement_id == Advertisement.id,
                            valid_source_pred,
                        ),
                    )
                    .order_by(Advertisement.id.asc())
                    .limit(batch_size + 1)
                )
            ).all()
        )
        has_more_purge = len(purgeable_ad_ids) > batch_size
        purge_ids = purgeable_ad_ids[:batch_size]

        ads_deleted = len(purge_ids)
        purge_affected_groups: list[UUID] = []
        if not dry_run and purge_ids:
            purge_affected_groups = list(
                (
                    await self.session.scalars(
                        select(CreativeGroupMember.group_id)
                        .where(CreativeGroupMember.advertisement_id.in_(purge_ids))
                        .distinct()
                    )
                ).all()
            )
            deleted_ads = (
                await self.session.execute(
                    delete(Advertisement)
                    .where(Advertisement.id.in_(purge_ids))
                    .returning(Advertisement.id)
                )
            ).all()
            ads_deleted = len(deleted_ads)

        # 2. Mixed-source ads (>= 1 valid source AND >= 1 uncleaned bad source):
        # Delete bad provider's creatives/observations, scrub metadata, and keep
        # the ad fail-closed quarantined without touching valid source rows.
        sibling = aliased(AdvertisementSource)
        sibling_valid = and_(
            sibling.advertisement_id == AdvertisementSource.advertisement_id,
            ~_bad_source_predicate(
                sibling,
                evaluated_at=evaluated_at,
                revoked_providers=revoked_providers,
            ),
        )
        needs_quarantine_work = or_(
            AdvertisementSource.permission_metadata.is_not(None),
            ~func.lower(AdvertisementSource.permission_status).in_(
                ("expired", "revoked", "denied")
            ),
            exists().where(
                Creative.advertisement_id == AdvertisementSource.advertisement_id,
                Creative.source_provider == AdvertisementSource.provider,
            ),
            exists().where(
                AdvertisementObservation.advertisement_id
                == AdvertisementSource.advertisement_id,
                AdvertisementObservation.provider == AdvertisementSource.provider,
            ),
            exists().where(
                AdTrackingSnapshot.advertisement_id
                == AdvertisementSource.advertisement_id,
                AdTrackingSnapshot.provider == AdvertisementSource.provider,
            ),
        )
        mixed_rows_all = (
            await self.session.execute(
                select(
                    AdvertisementSource.id,
                    AdvertisementSource.advertisement_id,
                    AdvertisementSource.provider,
                    AdvertisementSource.permission_metadata,
                    AdvertisementSource.permission_status,
                )
                .where(
                    bad_source_pred,
                    exists().where(sibling_valid),
                    needs_quarantine_work,
                )
                .order_by(
                    AdvertisementSource.advertisement_id.asc(),
                    AdvertisementSource.provider.asc(),
                )
                .limit(batch_size + 1)
            )
        ).all()
        has_more_mixed = len(mixed_rows_all) > batch_size
        mixed_rows = mixed_rows_all[:batch_size]

        mixed_ad_ids: set[UUID] = set()
        provider_pairs: list[tuple[UUID, str]] = []
        source_ids_to_quarantine: list[UUID] = []
        for row in mixed_rows:
            mixed_ad_ids.add(row.advertisement_id)
            provider_pairs.append((row.advertisement_id, row.provider))
            if row.permission_metadata is not None or row.permission_status.casefold() not in {
                "expired",
                "revoked",
                "denied",
            }:
                source_ids_to_quarantine.append(row.id)

        creatives_deleted = 0
        observations_deleted = 0
        snapshots_deleted = 0
        sources_quarantined = len(source_ids_to_quarantine)
        if provider_pairs:
            creatives_deleted = await self._clean_mixed_creatives(
                provider_pairs, dry_run=dry_run
            )
            observations_deleted = await self._clean_mixed_observations(
                provider_pairs, dry_run=dry_run
            )
            snapshots_deleted += await self._clean_mixed_ad_snapshots(
                provider_pairs, dry_run=dry_run
            )
            if not dry_run and source_ids_to_quarantine:
                await self.session.execute(
                    update(AdvertisementSource)
                    .where(AdvertisementSource.id.in_(source_ids_to_quarantine))
                    .values(
                        permission_metadata=None,
                        permission_status="expired",
                    )
                )

        # 3. Any stray non-public creative URLs.
        creative_url_ids = list(
            (
                await self.session.scalars(
                    select(Creative.id)
                    .where(
                        Creative.media_url.is_not(None),
                        Creative.media_url_kind.not_in(("public", "cdn_signed")),
                    )
                    .order_by(Creative.id.asc())
                    .limit(batch_size + 1)
                )
            ).all()
        )
        has_more_urls = len(creative_url_ids) > batch_size
        url_ids = creative_url_ids[:batch_size]
        creative_urls_cleared = len(url_ids)
        if not dry_run and url_ids:
            await self.session.execute(
                update(Creative).where(Creative.id.in_(url_ids)).values(media_url=None)
            )

        # 4. Orphaned fanpages no longer referenced by any advertisement.
        orphan_page_ids = list(
            (
                await self.session.scalars(
                    select(Fanpage.id)
                    .where(
                        ~exists().where(
                            Advertisement.platform == Fanpage.platform,
                            Advertisement.page_id == Fanpage.page_id,
                        )
                    )
                    .order_by(Fanpage.id.asc())
                    .limit(batch_size + 1)
                )
            ).all()
        )
        has_more_pages = len(orphan_page_ids) > batch_size
        page_ids = orphan_page_ids[:batch_size]
        fanpages_deleted = len(page_ids)
        if not dry_run and page_ids:
            deleted_pages = (
                await self.session.execute(
                    delete(Fanpage)
                    .where(Fanpage.id.in_(page_ids))
                    .returning(Fanpage.id)
                )
            ).all()
            fanpages_deleted = len(deleted_pages)

        # 5. Revoked/expired provider fanpage snapshots and pruned creative group snapshots.
        fp_snaps_cleaned, has_more_fp_snaps = await self._clean_revoked_fanpage_snapshots(
            evaluated_at=evaluated_at,
            revoked_providers=revoked_providers,
            batch_size=batch_size,
            dry_run=dry_run,
        )
        snapshots_deleted += fp_snaps_cleaned

        # 6. Terminal collector job logs older than retention window.
        jobs_deleted = await CollectorJobRepository(
            self.session
        ).delete_expired_completed_jobs(
            completed_before=job_completed_before,
            limit=batch_size,
            dry_run=dry_run,
        )

        cg_snaps_pruned = 0
        affected_score_ad_ids: set[UUID] = set(mixed_ad_ids)
        if purge_affected_groups:
            sibling_ids = list(
                (
                    await self.session.scalars(
                        select(CreativeGroupMember.advertisement_id).where(
                            CreativeGroupMember.group_id.in_(purge_affected_groups)
                        )
                    )
                ).all()
            )
            affected_score_ad_ids.update(sibling_ids)
        if mixed_ad_ids:
            mixed_group_ids = list(
                (
                    await self.session.scalars(
                        select(CreativeGroupMember.group_id)
                        .where(CreativeGroupMember.advertisement_id.in_(sorted(mixed_ad_ids)))
                        .distinct()
                    )
                ).all()
            )
            if mixed_group_ids:
                mixed_sib_ids = list(
                    (
                        await self.session.scalars(
                            select(CreativeGroupMember.advertisement_id).where(
                                CreativeGroupMember.group_id.in_(mixed_group_ids)
                            )
                        )
                    ).all()
                )
                affected_score_ad_ids.update(mixed_sib_ids)

        if not dry_run:
            dup_repo = DuplicateRepository(self.session)
            if mixed_ad_ids:
                await dup_repo.purge_ads_from_groups(sorted(mixed_ad_ids))
                await self.session.execute(
                    delete(CreativeGroupSnapshotMember).where(
                        CreativeGroupSnapshotMember.advertisement_id.in_(
                            sorted(mixed_ad_ids)
                        )
                    )
                )
            if purge_affected_groups:
                await dup_repo.refresh_or_prune_groups(purge_affected_groups)
            cg_snaps_pruned = await self._prune_small_creative_group_snapshots(
                batch_size=batch_size, dry_run=False
            )
            snapshots_deleted += cg_snaps_pruned
            scores_invalidated = await ScoringRepository(
                self.session
            ).invalidate_stale_or_revoked_scores(
                evaluated_at=evaluated_at,
                revoked_providers=revoked_providers,
                affected_ad_ids=sorted(affected_score_ad_ids),
                dry_run=False,
            )
            await self.session.flush()
        else:
            cg_snaps_pruned = await self._prune_small_creative_group_snapshots(
                batch_size=batch_size, dry_run=True
            )
            snapshots_deleted += cg_snaps_pruned
            scores_invalidated = await ScoringRepository(
                self.session
            ).invalidate_stale_or_revoked_scores(
                evaluated_at=evaluated_at,
                revoked_providers=revoked_providers,
                affected_ad_ids=sorted(affected_score_ad_ids),
                dry_run=True,
            )

        metric_counts = await EstimationRepository(self.session).cleanup(
            evaluated_at=evaluated_at, revoked_providers=revoked_providers,
            limit=batch_size, dry_run=dry_run,
        )
        return RetentionExecutionCounts(
            ads_deleted=ads_deleted,
            mixed_source_ads_quarantined=len(mixed_ad_ids),
            sources_quarantined=sources_quarantined,
            creatives_deleted=creatives_deleted,
            creative_urls_cleared=creative_urls_cleared,
            observations_deleted=observations_deleted,
            snapshots_deleted=snapshots_deleted,
            scores_invalidated=scores_invalidated,
            metric_evidence_deleted=metric_counts.evidence_deleted,
            estimates_invalidated=metric_counts.estimates_invalidated,
            analytics_invalidated=metric_counts.analytics_invalidated,
            fanpages_deleted=fanpages_deleted,
            jobs_deleted=jobs_deleted,
            has_more_work=(
                has_more_purge
                or metric_counts.has_more
                or has_more_mixed
                or has_more_urls
                or has_more_pages
                or has_more_fp_snaps
                or cg_snaps_pruned >= batch_size
                or jobs_deleted == batch_size
            ),
        )

    async def _clean_mixed_creatives(
        self, pairs: list[tuple[UUID, str]], *, dry_run: bool
    ) -> int:
        if dry_run:
            count = await self.session.scalar(
                select(func.count(Creative.id)).where(
                    tuple_(Creative.advertisement_id, Creative.source_provider).in_(
                        pairs
                    )
                )
            )
            return int(count or 0)
        deleted = (
            await self.session.execute(
                delete(Creative)
                .where(
                    tuple_(Creative.advertisement_id, Creative.source_provider).in_(
                        pairs
                    )
                )
                .returning(Creative.id)
            )
        ).all()
        return len(deleted)

    async def _clean_mixed_observations(
        self, pairs: list[tuple[UUID, str]], *, dry_run: bool
    ) -> int:
        if dry_run:
            count = await self.session.scalar(
                select(func.count(AdvertisementObservation.id)).where(
                    tuple_(
                        AdvertisementObservation.advertisement_id,
                        AdvertisementObservation.provider,
                    ).in_(pairs)
                )
            )
            return int(count or 0)
        deleted = (
            await self.session.execute(
                delete(AdvertisementObservation)
                .where(
                    tuple_(
                        AdvertisementObservation.advertisement_id,
                        AdvertisementObservation.provider,
                    ).in_(pairs)
                )
                .returning(AdvertisementObservation.id)
            )
        ).all()
        return len(deleted)

    async def _clean_mixed_ad_snapshots(
        self, pairs: list[tuple[UUID, str]], *, dry_run: bool
    ) -> int:
        if dry_run:
            count = await self.session.scalar(
                select(func.count(AdTrackingSnapshot.id)).where(
                    tuple_(
                        AdTrackingSnapshot.advertisement_id,
                        AdTrackingSnapshot.provider,
                    ).in_(pairs)
                )
            )
            return int(count or 0)
        deleted = (
            await self.session.execute(
                delete(AdTrackingSnapshot)
                .where(
                    tuple_(
                        AdTrackingSnapshot.advertisement_id,
                        AdTrackingSnapshot.provider,
                    ).in_(pairs)
                )
                .returning(AdTrackingSnapshot.id)
            )
        ).all()
        return len(deleted)

    async def _clean_revoked_fanpage_snapshots(
        self,
        *,
        evaluated_at: datetime,
        revoked_providers: frozenset[str],
        batch_size: int,
        dry_run: bool,
    ) -> tuple[int, bool]:
        valid_source_exists = exists().where(
            Advertisement.platform == FanpageTrackingSnapshot.platform,
            Advertisement.page_id == FanpageTrackingSnapshot.page_id,
            AdvertisementSource.advertisement_id == Advertisement.id,
            AdvertisementSource.provider == FanpageTrackingSnapshot.provider,
            ~_bad_source_predicate(
                AdvertisementSource,
                evaluated_at=evaluated_at,
                revoked_providers=revoked_providers,
            ),
        )
        candidate_ids = list(
            (
                await self.session.scalars(
                    select(FanpageTrackingSnapshot.id)
                    .where(~valid_source_exists)
                    .order_by(FanpageTrackingSnapshot.id.asc())
                    .limit(batch_size + 1)
                )
            ).all()
        )
        has_more = len(candidate_ids) > batch_size
        target_ids = candidate_ids[:batch_size]
        if dry_run or not target_ids:
            return len(target_ids), has_more
        deleted = (
            await self.session.execute(
                delete(FanpageTrackingSnapshot)
                .where(FanpageTrackingSnapshot.id.in_(target_ids))
                .returning(FanpageTrackingSnapshot.id)
            )
        ).all()
        return len(deleted), has_more

    async def _prune_small_creative_group_snapshots(
        self, *, batch_size: int, dry_run: bool
    ) -> int:
        member_counts = (
            select(
                CreativeGroupSnapshotMember.snapshot_id.label("snapshot_id"),
                func.count(CreativeGroupSnapshotMember.id).label("cnt"),
            )
            .group_by(CreativeGroupSnapshotMember.snapshot_id)
            .cte("cg_snap_member_counts")
        )
        stale_snap_ids = list(
            (
                await self.session.scalars(
                    select(CreativeGroupSnapshotRecord.id)
                    .outerjoin(
                        member_counts,
                        member_counts.c.snapshot_id == CreativeGroupSnapshotRecord.id,
                    )
                    .where(func.coalesce(member_counts.c.cnt, 0) < 2)
                    .order_by(CreativeGroupSnapshotRecord.id.asc())
                    .limit(batch_size)
                )
            ).all()
        )
        if dry_run or not stale_snap_ids:
            return len(stale_snap_ids)
        deleted = (
            await self.session.execute(
                delete(CreativeGroupSnapshotRecord)
                .where(CreativeGroupSnapshotRecord.id.in_(stale_snap_ids))
                .returning(CreativeGroupSnapshotRecord.id)
            )
        ).all()
        return len(deleted)


def _bad_source_predicate(
    model: Any, *, evaluated_at: datetime, revoked_providers: frozenset[str]
) -> Any:
    clauses: list[Any] = [
        ~model.retention_policy.in_(VALID_RETENTION_POLICIES),
        and_(
            model.retention_policy == "until_expiry",
            model.retention_expires_at.is_(None),
        ),
        and_(
            model.retention_expires_at.is_not(None),
            model.retention_expires_at <= evaluated_at,
        ),
        func.lower(model.permission_status).in_(INVALID_PERMISSION_STATUSES),
    ]
    if revoked_providers:
        clauses.append(model.provider.in_(sorted(revoked_providers)))
    return or_(*clauses)
