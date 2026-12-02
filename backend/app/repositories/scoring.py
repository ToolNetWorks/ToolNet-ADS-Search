"""Indexed, O(1) batched PostgreSQL persistence & queries for Burst/Scaling scoring."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import and_, case, exists, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import (
    SCORING_ALGORITHM_VERSION,
    SCORING_CONFIG_VERSION,
    AdTrackingSnapshot,
    Advertisement,
    AdvertisementScore,
    AdvertisementSource,
    Creative,
    CreativeGroupMember,
    CreativeGroupSnapshotMember,
    CreativeGroupSnapshotRecord,
    Domain,
    ad_snapshot_domains,
)
from backend.app.models.domain import advertisement_domains
from backend.app.models.duplicate import DUPLICATE_ALGORITHM_VERSION
from backend.app.repositories.source_policy import (
    advertisement_source_policy_predicate,
    valid_source_row_predicate,
)


@dataclass(frozen=True)
class EvidenceReferenceRow:
    """Repository pointer to verified local snapshots/entities (no service coupling)."""

    kind: Literal[
        "advertisement",
        "ad_snapshot",
        "creative_group_snapshot",
        "creative_group",
        "fanpage_scope",
        "verified_domain_scope",
    ]
    reference_id: str
    provider: str | None = None
    snapshot_date: date | None = None
    observed_at: datetime | None = None
    last_confirmed_at: datetime | None = None
    observed_scope: str | None = None
    summary: str | None = None


@dataclass(frozen=True)
class ScoringCandidateRow:
    """Point-in-time authorized snapshot/context bundle returned by `ScoringRepository`."""

    advertisement_id: UUID
    platform: str
    library_id: str
    page_id: str | None
    country_code: str | None
    current_status: Literal["active", "inactive", "paused", "unknown"]
    start_date: date | None
    end_date: date | None
    first_seen_at: datetime
    last_seen_at: datetime
    duplicate_evidence_status: str | None
    latest_creative_count: int
    current_creative_group_id: UUID | None
    authorized_providers: tuple[str, ...]
    source_permission_valid: bool
    min_source_retention_expires_at: datetime | None
    calculated_at: datetime
    report_cutoff: date
    baseline_start: date
    baseline_end: date
    current_start: date
    current_end: date
    timezone_name: str = "UTC"
    contributing_providers: tuple[str, ...] = ()
    ad_baseline_observed_dates: tuple[date, ...] = ()
    ad_current_observed_dates: tuple[date, ...] = ()
    ad_current_active_dates: tuple[date, ...] = ()
    ad_verified_active_dates: tuple[date, ...] = ()
    ad_latest_confirmed_at: datetime | None = None
    ad_earliest_verified_observed_at: datetime | None = None
    context_scope_kind: Literal["fanpage", "verified_domain", "advertisement"] = (
        "advertisement"
    )
    context_scope_key: str = ""
    context_baseline_observed_dates: tuple[date, ...] = ()
    context_current_observed_dates: tuple[date, ...] = ()
    context_latest_confirmed_at: datetime | None = None
    baseline_observed_ads: int = 0
    baseline_active_ads: int = 0
    current_observed_ads: int = 0
    current_active_ads: int = 0
    current_newly_launched_ads_7d: int = 0
    current_ads_with_start_date_count: int = 0
    baseline_cluster_ads: int | None = None
    current_cluster_ads: int | None = None
    current_active_cluster_ads: int | None = None
    baseline_providers: tuple[str, ...] = ()
    current_providers: tuple[str, ...] = ()
    baseline_observed_scopes: tuple[str, ...] = ()
    current_observed_scopes: tuple[str, ...] = ()
    platform_consistent: bool = True
    evidence_references: tuple[EvidenceReferenceRow, ...] = field(default_factory=tuple)
    snapshot_references: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ScoreUpsertPayload:
    """Validated persistence payload mapped from service scoring output."""

    advertisement_id: UUID
    platform: str
    library_id: str
    algorithm_version: str
    config_version: str
    scoring_status: str
    burst_index: float | None
    scaling_score: float | None
    ready_to_scale_eligible: bool
    weekly_breakout_eligible: bool
    evaluated_providers: tuple[str, ...]
    score_expires_at: datetime | None
    calculated_at: datetime
    report_cutoff: date
    window_start: date
    window_end: date
    latest_confirmed_at: datetime | None
    context_scope_kind: str
    context_scope_key: str
    eligibility_reasons: tuple[str, ...]
    score_components: tuple[dict[str, Any], ...]
    data_coverage: dict[str, Any]
    snapshot_references: dict[str, Any]
    evidence_references: tuple[dict[str, Any], ...]
    data_limitations: tuple[str, ...]


@dataclass(frozen=True)
class PersistedScoreRow:
    """Authorized persisted row hydrated from `advertisement_scores`."""

    advertisement_id: UUID
    platform: str
    library_id: str
    algorithm_version: str
    config_version: str
    scoring_status: str
    burst_index: float | None
    scaling_score: float | None
    ready_to_scale_eligible: bool
    weekly_breakout_eligible: bool
    evaluated_providers: tuple[str, ...]
    score_expires_at: datetime | None
    calculated_at: datetime
    report_cutoff: date
    window_start: date
    window_end: date
    context_scope_kind: str
    context_scope_key: str
    eligibility_reasons: tuple[str, ...]
    score_components: tuple[dict[str, Any], ...]
    data_coverage: dict[str, Any]
    snapshot_references: dict[str, Any]
    evidence_references: tuple[dict[str, Any], ...]
    data_limitations: tuple[str, ...]


@dataclass(frozen=True)
class LoadedScoringBatch:
    """Authorized candidate inputs plus any explicitly requested unauthorized ad IDs."""

    candidates: tuple[ScoringCandidateRow, ...]
    unauthorized_ad_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class _TargetAdRow:
    id: UUID
    platform: str
    library_id: str
    page_id: str | None
    country_code: str | None
    status: str
    start_date: date | None
    end_date: date | None
    first_seen_at: datetime
    last_seen_at: datetime
    duplicate_evidence_status: str | None
    current_group_id: UUID | None
    creative_row_count: int


@dataclass(frozen=True)
class _ScopedWindowSummary:
    observed_ads: int
    active_ads: int
    newly_launched_ads_7d: int
    ads_with_start_date_count: int
    observed_dates: tuple[date, ...]
    providers: tuple[str, ...]
    observed_scopes: tuple[str, ...]
    latest_confirmed_at: datetime | None
    min_retention_expires_at: datetime | None


class ScoringRepository:
    """Session-scoped batched reads and idempotent upserts for `advertisement_scores`."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_due_tracking_ids(
        self,
        *,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        limit: int,
    ) -> list[UUID]:
        """Select a bounded batch whose real observations outdate their stored score."""
        if not permitted_providers:
            return []
        authorization = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
            evaluated_at=evaluated_at,
        )
        fresh_score = exists(
            select(AdvertisementScore.id).where(
                AdvertisementScore.advertisement_id == Advertisement.id,
                AdvertisementScore.algorithm_version == SCORING_ALGORITHM_VERSION,
                AdvertisementScore.config_version == SCORING_CONFIG_VERSION,
                AdvertisementScore.is_valid.is_(True),
                AdvertisementScore.calculated_at >= Advertisement.last_seen_at,
                or_(
                    Advertisement.duplicate_checked_at.is_(None),
                    AdvertisementScore.calculated_at >= Advertisement.duplicate_checked_at,
                ),
                AdvertisementScore.calculated_at >= evaluated_at - timedelta(hours=24),
                or_(
                    AdvertisementScore.score_expires_at.is_(None),
                    AdvertisementScore.score_expires_at > evaluated_at,
                ),
            )
        )
        rows = await self.session.scalars(
            select(Advertisement.id)
            .where(authorization, ~fresh_score)
            .order_by(Advertisement.last_seen_at, Advertisement.id)
            .limit(limit)
        )
        return list(rows)

    async def resolve_authorized_ad_id(
        self,
        *,
        advertisement_id: UUID | None = None,
        platform: str = "meta",
        library_id: str | None = None,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
    ) -> UUID | None:
        """Resolve one authorized advertisement UUID using identity & source policy."""

        if not permitted_providers:
            return None

        predicates: list[Any] = [
            advertisement_source_policy_predicate(
                permitted_providers=permitted_providers,
                evaluated_at=evaluated_at,
                provider_allowed_countries=provider_allowed_countries,
            )
        ]
        if advertisement_id is not None:
            predicates.append(Advertisement.id == advertisement_id)
        else:
            if not library_id:
                return None
            predicates.append(Advertisement.platform == platform)
            predicates.append(Advertisement.library_id == library_id)

        return await self.session.scalar(
            select(Advertisement.id).where(*predicates).limit(1)
        )

    async def resolve_authorized_ad_ids_for_page(
        self,
        *,
        platform: str,
        page_id: str,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        limit: int = 200,
    ) -> list[UUID]:
        if not permitted_providers or limit < 1:
            return []
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        rows = (
            await self.session.scalars(
                select(Advertisement.id)
                .where(
                    Advertisement.platform == platform,
                    Advertisement.page_id == page_id,
                    policy_pred,
                )
                .order_by(Advertisement.last_seen_at.desc(), Advertisement.id.desc())
                .limit(limit)
            )
        ).all()
        return list(rows)

    async def resolve_authorized_ad_ids_for_domain(
        self,
        *,
        registrable_domain: str,
        exact_hostnames: tuple[str, ...] = (),
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        limit: int = 200,
    ) -> list[UUID]:
        if not permitted_providers or limit < 1:
            return []
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        domain_filters: list[Any] = [Domain.verification_status == "verified"]
        if exact_hostnames:
            domain_filters.append(Domain.hostname.in_(sorted(set(exact_hostnames))))
        else:
            domain_filters.append(Domain.registrable_domain == registrable_domain)

        domain_exists = exists().where(
            advertisement_domains.c.advertisement_id == Advertisement.id,
            Domain.id == advertisement_domains.c.domain_id,
            *domain_filters,
        )
        rows = (
            await self.session.scalars(
                select(Advertisement.id)
                .where(domain_exists, policy_pred)
                .order_by(Advertisement.last_seen_at.desc(), Advertisement.id.desc())
                .limit(limit)
            )
        ).all()
        return list(rows)

    async def resolve_authorized_ad_ids_for_group(
        self,
        *,
        group_id: UUID,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        limit: int = 200,
    ) -> list[UUID]:
        if not permitted_providers or limit < 1:
            return []
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        rows = (
            await self.session.scalars(
                select(Advertisement.id)
                .select_from(CreativeGroupMember)
                .join(
                    Advertisement,
                    Advertisement.id == CreativeGroupMember.advertisement_id,
                )
                .where(
                    CreativeGroupMember.group_id == group_id,
                    CreativeGroupMember.algorithm_version
                    == DUPLICATE_ALGORITHM_VERSION,
                    policy_pred,
                )
                .order_by(Advertisement.last_seen_at.desc(), Advertisement.id.desc())
                .limit(limit)
            )
        ).all()
        return list(rows)

    async def load_batch_scoring_inputs(
        self,
        *,
        advertisement_ids: Sequence[UUID] | None,
        limit: int,
        cutoff_utc: datetime,
        report_cutoff: date,
        baseline_start: date,
        baseline_end: date,
        current_start: date,
        current_end: date,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        timezone_name: str = "UTC",
    ) -> LoadedScoringBatch:
        """Load O(1) batched inputs for up to `limit` ads without future leakage."""

        if not permitted_providers or limit < 1:
            return LoadedScoringBatch(candidates=(), unauthorized_ad_ids=())

        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=cutoff_utc,
            provider_allowed_countries=provider_allowed_countries,
        )

        # 1. Target ads + current creative group ID + creative count fallback (1 query)
        creative_count_subq = (
            select(func.count(Creative.id))
            .where(Creative.advertisement_id == Advertisement.id)
            .correlate(Advertisement)
            .scalar_subquery()
        )
        group_subq = (
            select(CreativeGroupMember.group_id)
            .where(
                CreativeGroupMember.advertisement_id == Advertisement.id,
                CreativeGroupMember.algorithm_version == DUPLICATE_ALGORITHM_VERSION,
            )
            .order_by(CreativeGroupMember.id.asc())
            .limit(1)
            .correlate(Advertisement)
            .scalar_subquery()
        )
        ad_stmt = select(
            Advertisement.id,
            Advertisement.platform,
            Advertisement.library_id,
            Advertisement.page_id,
            Advertisement.country_code,
            Advertisement.status,
            Advertisement.start_date,
            Advertisement.end_date,
            Advertisement.first_seen_at,
            Advertisement.last_seen_at,
            Advertisement.duplicate_evidence_status,
            group_subq.label("current_group_id"),
            creative_count_subq.label("creative_row_count"),
        ).where(policy_pred)

        requested_unique_ids: list[UUID] = []
        if advertisement_ids is not None:
            requested_unique_ids = list(dict.fromkeys(advertisement_ids))[:limit]
            if not requested_unique_ids:
                return LoadedScoringBatch(candidates=(), unauthorized_ad_ids=())
            ad_stmt = ad_stmt.where(Advertisement.id.in_(requested_unique_ids))
        else:
            ad_stmt = ad_stmt.order_by(
                Advertisement.last_seen_at.desc(), Advertisement.id.desc()
            ).limit(limit)

        raw_targets = (await self.session.execute(ad_stmt)).all()
        targets: list[_TargetAdRow] = [
            _TargetAdRow(
                id=r.id,
                platform=r.platform,
                library_id=r.library_id,
                page_id=r.page_id,
                country_code=r.country_code,
                status=r.status,
                start_date=r.start_date,
                end_date=r.end_date,
                first_seen_at=_ensure_utc(r.first_seen_at),
                last_seen_at=_ensure_utc(r.last_seen_at),
                duplicate_evidence_status=r.duplicate_evidence_status,
                current_group_id=r.current_group_id,
                creative_row_count=int(r.creative_row_count or 0),
            )
            for r in raw_targets
        ]
        found_ids = {t.id for t in targets}
        unauthorized = tuple(
            ad_id for ad_id in requested_unique_ids if ad_id not in found_ids
        )
        if not targets:
            return LoadedScoringBatch(candidates=(), unauthorized_ad_ids=unauthorized)

        target_ids = [t.id for t in targets]

        # 2. Authorized sources for targets (providers + min retention expiry)
        providers_by_ad, min_expiry_by_ad = await self._load_source_meta(target_ids)

        # 3. Verified snapshots for target ads up to cutoff (<= cutoff_utc and <= current_end)
        history_lookback_start = current_end - timedelta(days=365)
        ad_snaps_rows = (
            await self.session.execute(
                select(
                    AdTrackingSnapshot.id,
                    AdTrackingSnapshot.advertisement_id,
                    AdTrackingSnapshot.platform,
                    AdTrackingSnapshot.provider,
                    AdTrackingSnapshot.snapshot_date,
                    AdTrackingSnapshot.observed_at,
                    AdTrackingSnapshot.last_confirmed_at,
                    AdTrackingSnapshot.status,
                    AdTrackingSnapshot.creative_count,
                    AdTrackingSnapshot.observed_scope,
                )
                .where(
                    AdTrackingSnapshot.advertisement_id.in_(target_ids),
                    AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
                    AdTrackingSnapshot.observed_at <= cutoff_utc,
                    AdTrackingSnapshot.snapshot_date <= current_end,
                    AdTrackingSnapshot.snapshot_date >= history_lookback_start,
                )
                .order_by(
                    AdTrackingSnapshot.advertisement_id.asc(),
                    AdTrackingSnapshot.snapshot_date.asc(),
                    AdTrackingSnapshot.observed_at.desc(),
                    AdTrackingSnapshot.id.desc(),
                )
            )
        ).all()
        ad_snaps_map: dict[UUID, list[Any]] = defaultdict(list)
        for row in ad_snaps_rows:
            ad_snaps_map[row.advertisement_id].append(row)

        # 4. Verified registrable domains for targets without page_id (and evidence refs)
        verified_domain_by_ad = await self._load_primary_verified_domains(target_ids)

        # 5. Batched scoped metrics for Fanpage and Verified Domain contexts
        page_keys = sorted(
            {(t.platform, t.page_id) for t in targets if t.page_id is not None}
        )
        page_summaries = await self._load_fanpage_window_summaries(
            page_keys=page_keys,
            baseline_start=baseline_start,
            baseline_end=baseline_end,
            current_start=current_start,
            current_end=current_end,
            cutoff_utc=cutoff_utc,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
        )

        domain_keys = sorted(
            {
                verified_domain_by_ad[t.id]
                for t in targets
                if t.page_id is None and t.id in verified_domain_by_ad
            }
        )
        domain_summaries = await self._load_domain_window_summaries(
            registrable_domains=domain_keys,
            baseline_start=baseline_start,
            baseline_end=baseline_end,
            current_start=current_start,
            current_end=current_end,
            cutoff_utc=cutoff_utc,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
        )

        # 6. Point-in-time Creative Group cluster counts for targets (anti-merge/split leakage)
        cluster_data = await self._load_cluster_context_for_targets(
            targets=targets,
            baseline_start=baseline_start,
            baseline_end=baseline_end,
            current_start=current_start,
            current_end=current_end,
            cutoff_utc=cutoff_utc,
            permitted_providers=permitted_providers,
            provider_allowed_countries=provider_allowed_countries,
        )

        # Assemble immutable ScoringCandidateRow payloads deterministically
        candidates: list[ScoringCandidateRow] = []
        for t in targets:
            snaps = ad_snaps_map.get(t.id, [])
            ad_provs = providers_by_ad.get(t.id, ())
            min_expiry = min_expiry_by_ad.get(t.id)

            baseline_snaps = [
                s for s in snaps if baseline_start <= s.snapshot_date <= baseline_end
            ]
            current_snaps = [
                s for s in snaps if current_start <= s.snapshot_date <= current_end
            ]
            ad_base_dates = tuple(sorted({s.snapshot_date for s in baseline_snaps}))
            ad_curr_dates = tuple(sorted({s.snapshot_date for s in current_snaps}))

            # Latest snapshot per day for active checks so duplicate intraday scans stay clean
            latest_by_curr_day: dict[date, Any] = {}
            for s in current_snaps:
                if s.snapshot_date not in latest_by_curr_day:
                    latest_by_curr_day[s.snapshot_date] = s
            ad_curr_active_dates = tuple(
                sorted(
                    d for d, row in latest_by_curr_day.items() if row.status == "active"
                )
            )
            latest_by_all_day: dict[date, Any] = {}
            for s in snaps:
                if s.snapshot_date not in latest_by_all_day:
                    latest_by_all_day[s.snapshot_date] = s
            ad_all_active_dates = tuple(
                sorted(
                    d for d, row in latest_by_all_day.items() if row.status == "active"
                )
            )

            ad_latest_confirmed: datetime | None = None
            ad_earliest_observed: datetime | None = None
            latest_snap_creative_count = t.creative_row_count
            platform_ok = all(s.platform == t.platform for s in snaps)
            if snaps:
                ad_latest_confirmed = max(
                    _ensure_utc(s.last_confirmed_at) for s in snaps
                )
                ad_earliest_observed = min(_ensure_utc(s.observed_at) for s in snaps)
                latest_row = max(
                    snaps,
                    key=lambda r: (
                        r.snapshot_date,
                        _ensure_utc(r.observed_at),
                        _ensure_utc(r.last_confirmed_at),
                    ),
                )
                latest_snap_creative_count = max(
                    t.creative_row_count, int(latest_row.creative_count or 0)
                )

            # Determine compatible context scope
            scope_kind: Literal["fanpage", "verified_domain", "advertisement"]
            scope_key: str
            base_win: _ScopedWindowSummary | None = None
            curr_win: _ScopedWindowSummary | None = None
            if t.page_id is not None:
                scope_kind = "fanpage"
                scope_key = f"{t.platform}:{t.page_id}"
                pair = (t.platform, t.page_id)
                base_win = page_summaries.get(("baseline", pair))
                curr_win = page_summaries.get(("current", pair))
            elif t.id in verified_domain_by_ad:
                scope_kind = "verified_domain"
                scope_key = verified_domain_by_ad[t.id]
                base_win = domain_summaries.get(("baseline", scope_key))
                curr_win = domain_summaries.get(("current", scope_key))
            else:
                scope_kind = "advertisement"
                scope_key = str(t.id)
                base_win, curr_win = _summarize_single_ad_windows(
                    target=t,
                    baseline_snaps=baseline_snaps,
                    current_snaps=current_snaps,
                    baseline_start=baseline_start,
                    baseline_end=baseline_end,
                    current_start=current_start,
                    current_end=current_end,
                    min_expiry=min_expiry,
                )

            base_win = base_win or _empty_scoped_summary()
            curr_win = curr_win or _empty_scoped_summary()

            # Earliest expiry & union of all contributing providers across target + context + cluster
            c_info = cluster_data.get(t.id)
            contributing: set[str] = set(ad_provs)
            contributing.update(base_win.providers)
            contributing.update(curr_win.providers)
            all_expiries: list[datetime] = []
            if min_expiry is not None:
                all_expiries.append(min_expiry)
            if base_win.min_retention_expires_at is not None:
                all_expiries.append(base_win.min_retention_expires_at)
            if curr_win.min_retention_expires_at is not None:
                all_expiries.append(curr_win.min_retention_expires_at)

            base_cluster_ads: int | None
            curr_cluster_ads: int | None
            curr_active_cluster_ads: int | None
            cluster_snap_refs: list[str] = []
            if c_info is not None:
                contributing.update(c_info["providers"])
                if c_info["min_expiry"] is not None:
                    all_expiries.append(c_info["min_expiry"])
                base_cluster_ads = c_info["baseline_members"]
                curr_cluster_ads = c_info["current_members"]
                curr_active_cluster_ads = c_info["current_active_members"]
                cluster_snap_refs = c_info["snapshot_ids"]
            elif (
                t.duplicate_evidence_status in {"clustered", "evaluated_unique"}
                or latest_snap_creative_count >= 1
            ):
                base_cluster_ads = 1
                curr_cluster_ads = 1
                curr_active_cluster_ads = 1 if t.status == "active" else 0
            else:
                base_cluster_ads = None
                curr_cluster_ads = None
                curr_active_cluster_ads = None

            # Keep latest <= 5 ad snapshot refs for explainable evidence without bloat
            evidence_refs: list[EvidenceReferenceRow] = [
                EvidenceReferenceRow(
                    kind="advertisement",
                    reference_id=str(t.id),
                    observed_scope=scope_key,
                    summary=f"{t.platform}:{t.library_id} status={t.status}",
                )
            ]
            for s in sorted(
                current_snaps or baseline_snaps,
                key=lambda x: (_ensure_utc(x.observed_at), x.snapshot_date),
                reverse=True,
            )[:3]:
                evidence_refs.append(
                    EvidenceReferenceRow(
                        kind="ad_snapshot",
                        reference_id=str(s.id),
                        provider=s.provider,
                        snapshot_date=s.snapshot_date,
                        observed_at=_ensure_utc(s.observed_at),
                        last_confirmed_at=_ensure_utc(s.last_confirmed_at),
                        observed_scope=s.observed_scope,
                        summary=f"status={s.status}, creatives={s.creative_count}",
                    )
                )
            for cg_snap_id in cluster_snap_refs[:2]:
                evidence_refs.append(
                    EvidenceReferenceRow(
                        kind="creative_group_snapshot",
                        reference_id=cg_snap_id,
                        summary="Immutable point-in-time creative cluster snapshot",
                    )
                )

            snap_ref_payload = {
                "ad_snapshot_ids": [str(s.id) for s in current_snaps[-5:]],
                "baseline_snapshot_ids": [str(s.id) for s in baseline_snaps[-5:]],
                "creative_group_snapshot_ids": cluster_snap_refs[:5],
                "current_creative_group_id": (
                    str(t.current_group_id) if t.current_group_id else None
                ),
                "context_scope_kind": scope_kind,
                "context_scope_key": scope_key,
            }

            context_latest_confirmed = (
                curr_win.latest_confirmed_at or base_win.latest_confirmed_at
            )
            effective_min_expiry = min(all_expiries) if all_expiries else None

            candidates.append(
                ScoringCandidateRow(
                    advertisement_id=t.id,
                    platform=t.platform,
                    library_id=t.library_id,
                    page_id=t.page_id,
                    country_code=t.country_code,
                    current_status=_normalize_delivery_status(t.status),
                    start_date=t.start_date,
                    end_date=t.end_date,
                    first_seen_at=t.first_seen_at,
                    last_seen_at=t.last_seen_at,
                    duplicate_evidence_status=t.duplicate_evidence_status,
                    latest_creative_count=latest_snap_creative_count,
                    current_creative_group_id=t.current_group_id,
                    authorized_providers=ad_provs,
                    contributing_providers=tuple(sorted(contributing)),
                    source_permission_valid=bool(ad_provs),
                    min_source_retention_expires_at=effective_min_expiry,
                    calculated_at=cutoff_utc,
                    report_cutoff=report_cutoff,
                    baseline_start=baseline_start,
                    baseline_end=baseline_end,
                    current_start=current_start,
                    current_end=current_end,
                    timezone_name=timezone_name,
                    ad_baseline_observed_dates=ad_base_dates,
                    ad_current_observed_dates=ad_curr_dates,
                    ad_current_active_dates=ad_curr_active_dates,
                    ad_verified_active_dates=ad_all_active_dates,
                    ad_latest_confirmed_at=ad_latest_confirmed,
                    ad_earliest_verified_observed_at=ad_earliest_observed,
                    context_scope_kind=scope_kind,
                    context_scope_key=scope_key,
                    context_baseline_observed_dates=base_win.observed_dates,
                    context_current_observed_dates=curr_win.observed_dates,
                    context_latest_confirmed_at=context_latest_confirmed,
                    baseline_observed_ads=base_win.observed_ads,
                    baseline_active_ads=base_win.active_ads,
                    current_observed_ads=curr_win.observed_ads,
                    current_active_ads=curr_win.active_ads,
                    current_newly_launched_ads_7d=curr_win.newly_launched_ads_7d,
                    current_ads_with_start_date_count=curr_win.ads_with_start_date_count,
                    baseline_cluster_ads=base_cluster_ads,
                    current_cluster_ads=curr_cluster_ads,
                    current_active_cluster_ads=curr_active_cluster_ads,
                    baseline_providers=base_win.providers,
                    current_providers=curr_win.providers,
                    baseline_observed_scopes=base_win.observed_scopes,
                    current_observed_scopes=curr_win.observed_scopes,
                    platform_consistent=platform_ok,
                    evidence_references=tuple(evidence_refs),
                    snapshot_references=snap_ref_payload,
                )
            )

        return LoadedScoringBatch(
            candidates=tuple(candidates), unauthorized_ad_ids=unauthorized
        )

    async def upsert_scores_batch(self, results: Sequence[ScoreUpsertPayload]) -> int:
        """Idempotently persist calculated scoring results ordered deterministically."""

        if not results:
            return 0

        deduped = {
            (r.advertisement_id, r.algorithm_version, r.config_version): r
            for r in sorted(
                results,
                key=lambda item: (
                    str(item.advertisement_id),
                    item.algorithm_version,
                    item.config_version,
                ),
            )
        }
        payloads: list[dict[str, Any]] = []
        for item in deduped.values():
            payloads.append(
                {
                    "id": uuid4(),
                    "advertisement_id": item.advertisement_id,
                    "platform": item.platform,
                    "library_id": item.library_id,
                    "algorithm_version": item.algorithm_version,
                    "config_version": item.config_version,
                    "scoring_status": item.scoring_status,
                    "burst_index": (
                        Decimal(f"{item.burst_index:.4f}")
                        if item.burst_index is not None
                        else None
                    ),
                    "scaling_score": (
                        Decimal(f"{item.scaling_score:.4f}")
                        if item.scaling_score is not None
                        else None
                    ),
                    "ready_to_scale_eligible": item.ready_to_scale_eligible,
                    "weekly_breakout_eligible": item.weekly_breakout_eligible,
                    "is_valid": True,
                    "invalidation_reason": None,
                    "invalidated_at": None,
                    "evaluated_providers": sorted(set(item.evaluated_providers)),
                    "score_expires_at": item.score_expires_at,
                    "calculated_at": _ensure_utc(item.calculated_at),
                    "report_cutoff": item.report_cutoff,
                    "window_start": item.window_start,
                    "window_end": item.window_end,
                    "latest_confirmed_at": (
                        _ensure_utc(item.latest_confirmed_at)
                        if item.latest_confirmed_at is not None
                        else None
                    ),
                    "context_scope_kind": item.context_scope_kind,
                    "context_scope_key": item.context_scope_key,
                    "eligibility_reasons": list(item.eligibility_reasons),
                    "score_components": list(item.score_components),
                    "data_coverage": dict(item.data_coverage),
                    "snapshot_references": dict(item.snapshot_references),
                    "evidence_references": list(item.evidence_references),
                    "data_limitations": list(item.data_limitations),
                }
            )

        stmt = pg_insert(AdvertisementScore).values(payloads)
        excluded = stmt.excluded
        upsert_stmt = stmt.on_conflict_do_update(
            index_elements=["advertisement_id", "algorithm_version", "config_version"],
            set_={
                "scoring_status": excluded.scoring_status,
                "burst_index": excluded.burst_index,
                "scaling_score": excluded.scaling_score,
                "ready_to_scale_eligible": excluded.ready_to_scale_eligible,
                "weekly_breakout_eligible": excluded.weekly_breakout_eligible,
                "is_valid": literal(True),
                "invalidation_reason": literal(None),
                "invalidated_at": literal(None),
                "evaluated_providers": excluded.evaluated_providers,
                "score_expires_at": excluded.score_expires_at,
                "calculated_at": excluded.calculated_at,
                "report_cutoff": excluded.report_cutoff,
                "window_start": excluded.window_start,
                "window_end": excluded.window_end,
                "latest_confirmed_at": excluded.latest_confirmed_at,
                "context_scope_kind": excluded.context_scope_kind,
                "context_scope_key": excluded.context_scope_key,
                "eligibility_reasons": excluded.eligibility_reasons,
                "score_components": excluded.score_components,
                "data_coverage": excluded.data_coverage,
                "snapshot_references": excluded.snapshot_references,
                "evidence_references": excluded.evidence_references,
                "data_limitations": excluded.data_limitations,
                "updated_at": func.now(),
            },
        )
        await self.session.execute(upsert_stmt)
        await self.session.flush()
        return len(payloads)

    async def get_authorized_score(
        self,
        *,
        advertisement_id: UUID,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
        evaluated_at: datetime,
        algorithm_version: str = SCORING_ALGORITHM_VERSION,
        config_version: str = SCORING_CONFIG_VERSION,
    ) -> PersistedScoreRow | None:
        """Fetch persisted score fail-closed against revoked/expired provenance."""

        if not permitted_providers:
            return None

        ad_policy = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=evaluated_at,
            provider_allowed_countries=provider_allowed_countries,
        )
        permitted_json = literal(sorted(permitted_providers), type_=JSONB)
        row = (
            await self.session.scalars(
                select(AdvertisementScore)
                .join(
                    Advertisement,
                    Advertisement.id == AdvertisementScore.advertisement_id,
                )
                .where(
                    AdvertisementScore.advertisement_id == advertisement_id,
                    AdvertisementScore.algorithm_version == algorithm_version,
                    AdvertisementScore.config_version == config_version,
                    AdvertisementScore.is_valid.is_(True),
                    or_(
                        AdvertisementScore.score_expires_at.is_(None),
                        AdvertisementScore.score_expires_at > evaluated_at,
                    ),
                    AdvertisementScore.evaluated_providers.op("<@")(permitted_json),
                    ad_policy,
                )
                .limit(1)
            )
        ).first()
        if row is None:
            return None

        return _row_to_persisted_score_row(row)

    async def invalidate_scores_for_ads(
        self,
        ad_ids: Sequence[UUID],
        *,
        invalidated_at: datetime,
        reason: str = "source_revoked_or_expired",
    ) -> int:
        if not ad_ids:
            return 0
        ids_sorted = sorted(set(ad_ids))
        res = (
            await self.session.execute(
                update(AdvertisementScore)
                .where(
                    AdvertisementScore.advertisement_id.in_(ids_sorted),
                    AdvertisementScore.is_valid.is_(True),
                )
                .values(
                    is_valid=False,
                    scoring_status="INSUFFICIENT_DATA",
                    burst_index=None,
                    scaling_score=None,
                    ready_to_scale_eligible=False,
                    weekly_breakout_eligible=False,
                    invalidation_reason=reason,
                    invalidated_at=invalidated_at,
                )
                .returning(AdvertisementScore.id)
            )
        ).all()
        return len(res)

    async def invalidate_stale_or_revoked_scores(
        self,
        *,
        evaluated_at: datetime,
        revoked_providers: frozenset[str] = frozenset(),
        affected_ad_ids: Sequence[UUID] = (),
        dry_run: bool = False,
    ) -> int:
        """Invalidate or count valid score rows referencing revoked/expired provenance."""

        triggers: list[Any] = [
            and_(
                AdvertisementScore.score_expires_at.is_not(None),
                AdvertisementScore.score_expires_at <= evaluated_at,
            ),
        ]
        if affected_ad_ids:
            triggers.append(
                AdvertisementScore.advertisement_id.in_(sorted(set(affected_ad_ids)))
            )
        for provider in sorted(revoked_providers):
            triggers.append(
                AdvertisementScore.evaluated_providers.op("@>")(
                    literal([provider], type_=JSONB)
                )
            )

        pred = and_(AdvertisementScore.is_valid.is_(True), or_(*triggers))
        if dry_run:
            count = await self.session.scalar(
                select(func.count(AdvertisementScore.id)).where(pred)
            )
            return int(count or 0)

        res = (
            await self.session.execute(
                update(AdvertisementScore)
                .where(pred)
                .values(
                    is_valid=False,
                    scoring_status="INSUFFICIENT_DATA",
                    burst_index=None,
                    scaling_score=None,
                    ready_to_scale_eligible=False,
                    weekly_breakout_eligible=False,
                    invalidation_reason="retention_or_source_revoked",
                    invalidated_at=evaluated_at,
                )
                .returning(AdvertisementScore.id)
            )
        ).all()
        return len(res)

    async def _load_source_meta(
        self, ad_ids: Sequence[UUID]
    ) -> tuple[dict[UUID, tuple[str, ...]], dict[UUID, datetime | None]]:
        rows = (
            await self.session.execute(
                select(
                    AdvertisementSource.advertisement_id,
                    AdvertisementSource.provider,
                    AdvertisementSource.retention_expires_at,
                )
                .where(AdvertisementSource.advertisement_id.in_(ad_ids))
                .order_by(
                    AdvertisementSource.advertisement_id.asc(),
                    AdvertisementSource.provider.asc(),
                )
            )
        ).all()
        provs: dict[UUID, list[str]] = defaultdict(list)
        expiries: dict[UUID, list[datetime]] = defaultdict(list)
        for r in rows:
            provs[r.advertisement_id].append(r.provider)
            if r.retention_expires_at is not None:
                expiries[r.advertisement_id].append(_ensure_utc(r.retention_expires_at))
        return (
            {k: tuple(sorted(set(v))) for k, v in provs.items()},
            {k: min(v) for k, v in expiries.items() if v},
        )

    async def _load_primary_verified_domains(
        self, ad_ids: Sequence[UUID]
    ) -> dict[UUID, str]:
        rows = (
            await self.session.execute(
                select(
                    advertisement_domains.c.advertisement_id,
                    Domain.registrable_domain,
                )
                .select_from(
                    advertisement_domains.join(
                        Domain, Domain.id == advertisement_domains.c.domain_id
                    )
                )
                .where(
                    advertisement_domains.c.advertisement_id.in_(ad_ids),
                    Domain.verification_status == "verified",
                )
                .order_by(
                    advertisement_domains.c.advertisement_id.asc(),
                    Domain.registrable_domain.asc(),
                )
            )
        ).all()
        result: dict[UUID, str] = {}
        for r in rows:
            result.setdefault(r.advertisement_id, r.registrable_domain)
        return result

    async def _load_fanpage_window_summaries(
        self,
        *,
        page_keys: Sequence[tuple[str, str]],
        baseline_start: date,
        baseline_end: date,
        current_start: date,
        current_end: date,
        cutoff_utc: datetime,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
    ) -> dict[tuple[str, tuple[str, str]], _ScopedWindowSummary]:
        if not page_keys:
            return {}

        platforms = sorted({p for p, _ in page_keys})
        page_ids = sorted({pid for _, pid in page_keys})
        allowed_pairs = set(page_keys)
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=cutoff_utc,
            provider_allowed_countries=provider_allowed_countries,
        )
        window_bucket = case(
            (AdTrackingSnapshot.snapshot_date >= current_start, literal("current")),
            else_=literal("baseline"),
        )
        common_where = [
            AdTrackingSnapshot.platform.in_(platforms),
            AdTrackingSnapshot.page_id.in_(page_ids),
            AdTrackingSnapshot.snapshot_date >= baseline_start,
            AdTrackingSnapshot.snapshot_date <= current_end,
            AdTrackingSnapshot.observed_at <= cutoff_utc,
            AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
            policy_pred,
        ]

        # Distinct per-ad latest snapshot state inside each (window, platform, page_id)
        per_ad_win = (
            select(
                window_bucket.label("win"),
                AdTrackingSnapshot.platform.label("platform"),
                AdTrackingSnapshot.page_id.label("page_id"),
                AdTrackingSnapshot.advertisement_id.label("ad_id"),
                AdTrackingSnapshot.status.label("status"),
                AdTrackingSnapshot.start_date.label("start_date"),
                AdTrackingSnapshot.last_confirmed_at.label("last_confirmed_at"),
            )
            .select_from(AdTrackingSnapshot)
            .join(
                Advertisement, Advertisement.id == AdTrackingSnapshot.advertisement_id
            )
            .where(*common_where)
            .ext(
                distinct_on(
                    window_bucket,
                    AdTrackingSnapshot.platform,
                    AdTrackingSnapshot.page_id,
                    AdTrackingSnapshot.advertisement_id,
                )
            )
            .order_by(
                window_bucket.asc(),
                AdTrackingSnapshot.platform.asc(),
                AdTrackingSnapshot.page_id.asc(),
                AdTrackingSnapshot.advertisement_id.asc(),
                AdTrackingSnapshot.observed_at.desc(),
                AdTrackingSnapshot.last_confirmed_at.desc(),
                AdTrackingSnapshot.id.desc(),
            )
            .cte("fp_ad_win")
        )

        agg_rows = (
            await self.session.execute(
                select(
                    per_ad_win.c.win,
                    per_ad_win.c.platform,
                    per_ad_win.c.page_id,
                    func.count().label("observed_ads"),
                    func.count()
                    .filter(per_ad_win.c.status == "active")
                    .label("active_ads"),
                    func.count()
                    .filter(
                        and_(
                            per_ad_win.c.win == "current",
                            per_ad_win.c.start_date.is_not(None),
                            per_ad_win.c.start_date >= current_start,
                            per_ad_win.c.start_date <= current_end,
                        )
                    )
                    .label("newly_launched_ads_7d"),
                    func.count()
                    .filter(per_ad_win.c.start_date.is_not(None))
                    .label("ads_with_start_date_count"),
                    func.max(per_ad_win.c.last_confirmed_at).label(
                        "latest_confirmed_at"
                    ),
                ).group_by(
                    per_ad_win.c.win,
                    per_ad_win.c.platform,
                    per_ad_win.c.page_id,
                )
            )
        ).all()

        # Distinct dates, providers, observed_scopes, and min expiry per (win, platform, page_id)
        meta_rows = (
            await self.session.execute(
                select(
                    window_bucket.label("win"),
                    AdTrackingSnapshot.platform,
                    AdTrackingSnapshot.page_id,
                    AdTrackingSnapshot.snapshot_date,
                    AdTrackingSnapshot.provider,
                    AdTrackingSnapshot.observed_scope,
                )
                .select_from(AdTrackingSnapshot)
                .join(
                    Advertisement,
                    Advertisement.id == AdTrackingSnapshot.advertisement_id,
                )
                .where(*common_where)
                .distinct()
            )
        ).all()

        valid_src_pred = valid_source_row_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=cutoff_utc,
            provider_allowed_countries=provider_allowed_countries,
        )
        expiry_rows = (
            await self.session.execute(
                select(
                    Advertisement.platform,
                    Advertisement.page_id,
                    func.min(AdvertisementSource.retention_expires_at).label(
                        "min_expiry"
                    ),
                )
                .select_from(Advertisement)
                .join(
                    AdvertisementSource,
                    AdvertisementSource.advertisement_id == Advertisement.id,
                )
                .where(
                    Advertisement.platform.in_(platforms),
                    Advertisement.page_id.in_(page_ids),
                    AdvertisementSource.retention_expires_at.is_not(None),
                    valid_src_pred,
                )
                .group_by(Advertisement.platform, Advertisement.page_id)
            )
        ).all()
        expiry_by_pair: dict[tuple[str, str], datetime] = {
            (r.platform, r.page_id): _ensure_utc(r.min_expiry)
            for r in expiry_rows
            if (r.platform, r.page_id) in allowed_pairs and r.min_expiry is not None
        }

        dates_map: dict[tuple[str, tuple[str, str]], set[date]] = defaultdict(set)
        provs_map: dict[tuple[str, tuple[str, str]], set[str]] = defaultdict(set)
        scopes_map: dict[tuple[str, tuple[str, str]], set[str]] = defaultdict(set)
        for m in meta_rows:
            pair = (m.platform, m.page_id)
            if pair not in allowed_pairs:
                continue
            key = (m.win, pair)
            dates_map[key].add(m.snapshot_date)
            provs_map[key].add(m.provider)
            scopes_map[key].add(m.observed_scope)

        summaries: dict[tuple[str, tuple[str, str]], _ScopedWindowSummary] = {}
        for r in agg_rows:
            pair = (r.platform, r.page_id)
            if pair not in allowed_pairs:
                continue
            key = (r.win, pair)
            summaries[key] = _ScopedWindowSummary(
                observed_ads=int(r.observed_ads or 0),
                active_ads=int(r.active_ads or 0),
                newly_launched_ads_7d=int(r.newly_launched_ads_7d or 0),
                ads_with_start_date_count=int(r.ads_with_start_date_count or 0),
                observed_dates=tuple(sorted(dates_map.get(key, set()))),
                providers=tuple(sorted(provs_map.get(key, set()))),
                observed_scopes=tuple(sorted(scopes_map.get(key, set()))),
                latest_confirmed_at=(
                    _ensure_utc(r.latest_confirmed_at)
                    if r.latest_confirmed_at is not None
                    else None
                ),
                min_retention_expires_at=expiry_by_pair.get(pair),
            )
        return summaries

    async def _load_domain_window_summaries(
        self,
        *,
        registrable_domains: Sequence[str],
        baseline_start: date,
        baseline_end: date,
        current_start: date,
        current_end: date,
        cutoff_utc: datetime,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
    ) -> dict[tuple[str, str], _ScopedWindowSummary]:
        if not registrable_domains:
            return {}

        dom_list = sorted(set(registrable_domains))
        policy_pred = advertisement_source_policy_predicate(
            permitted_providers=permitted_providers,
            evaluated_at=cutoff_utc,
            provider_allowed_countries=provider_allowed_countries,
        )
        window_bucket = case(
            (AdTrackingSnapshot.snapshot_date >= current_start, literal("current")),
            else_=literal("baseline"),
        )
        common_where = [
            Domain.registrable_domain.in_(dom_list),
            Domain.verification_status == "verified",
            AdTrackingSnapshot.snapshot_date >= baseline_start,
            AdTrackingSnapshot.snapshot_date <= current_end,
            AdTrackingSnapshot.observed_at <= cutoff_utc,
            AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
            policy_pred,
        ]

        per_ad_win = (
            select(
                window_bucket.label("win"),
                Domain.registrable_domain.label("reg_dom"),
                AdTrackingSnapshot.advertisement_id.label("ad_id"),
                AdTrackingSnapshot.status.label("status"),
                AdTrackingSnapshot.start_date.label("start_date"),
                AdTrackingSnapshot.last_confirmed_at.label("last_confirmed_at"),
            )
            .select_from(AdTrackingSnapshot)
            .join(
                Advertisement, Advertisement.id == AdTrackingSnapshot.advertisement_id
            )
            .join(
                ad_snapshot_domains,
                ad_snapshot_domains.c.snapshot_id == AdTrackingSnapshot.id,
            )
            .join(Domain, Domain.id == ad_snapshot_domains.c.domain_id)
            .where(*common_where)
            .ext(
                distinct_on(
                    window_bucket,
                    Domain.registrable_domain,
                    AdTrackingSnapshot.advertisement_id,
                )
            )
            .order_by(
                window_bucket.asc(),
                Domain.registrable_domain.asc(),
                AdTrackingSnapshot.advertisement_id.asc(),
                AdTrackingSnapshot.observed_at.desc(),
                AdTrackingSnapshot.last_confirmed_at.desc(),
                AdTrackingSnapshot.id.desc(),
            )
            .cte("dom_ad_win")
        )

        agg_rows = (
            await self.session.execute(
                select(
                    per_ad_win.c.win,
                    per_ad_win.c.reg_dom,
                    func.count().label("observed_ads"),
                    func.count()
                    .filter(per_ad_win.c.status == "active")
                    .label("active_ads"),
                    func.count()
                    .filter(
                        and_(
                            per_ad_win.c.win == "current",
                            per_ad_win.c.start_date.is_not(None),
                            per_ad_win.c.start_date >= current_start,
                            per_ad_win.c.start_date <= current_end,
                        )
                    )
                    .label("newly_launched_ads_7d"),
                    func.count()
                    .filter(per_ad_win.c.start_date.is_not(None))
                    .label("ads_with_start_date_count"),
                    func.max(per_ad_win.c.last_confirmed_at).label(
                        "latest_confirmed_at"
                    ),
                ).group_by(per_ad_win.c.win, per_ad_win.c.reg_dom)
            )
        ).all()

        meta_rows = (
            await self.session.execute(
                select(
                    window_bucket.label("win"),
                    Domain.registrable_domain.label("reg_dom"),
                    AdTrackingSnapshot.snapshot_date,
                    AdTrackingSnapshot.provider,
                    AdTrackingSnapshot.observed_scope,
                )
                .select_from(AdTrackingSnapshot)
                .join(
                    Advertisement,
                    Advertisement.id == AdTrackingSnapshot.advertisement_id,
                )
                .join(
                    ad_snapshot_domains,
                    ad_snapshot_domains.c.snapshot_id == AdTrackingSnapshot.id,
                )
                .join(Domain, Domain.id == ad_snapshot_domains.c.domain_id)
                .where(*common_where)
                .distinct()
            )
        ).all()

        dates_map: dict[tuple[str, str], set[date]] = defaultdict(set)
        provs_map: dict[tuple[str, str], set[str]] = defaultdict(set)
        scopes_map: dict[tuple[str, str], set[str]] = defaultdict(set)
        for m in meta_rows:
            key = (m.win, m.reg_dom)
            dates_map[key].add(m.snapshot_date)
            provs_map[key].add(m.provider)
            scopes_map[key].add(m.observed_scope)

        summaries: dict[tuple[str, str], _ScopedWindowSummary] = {}
        for r in agg_rows:
            key = (r.win, r.reg_dom)
            summaries[key] = _ScopedWindowSummary(
                observed_ads=int(r.observed_ads or 0),
                active_ads=int(r.active_ads or 0),
                newly_launched_ads_7d=int(r.newly_launched_ads_7d or 0),
                ads_with_start_date_count=int(r.ads_with_start_date_count or 0),
                observed_dates=tuple(sorted(dates_map.get(key, set()))),
                providers=tuple(sorted(provs_map.get(key, set()))),
                observed_scopes=tuple(sorted(scopes_map.get(key, set()))),
                latest_confirmed_at=(
                    _ensure_utc(r.latest_confirmed_at)
                    if r.latest_confirmed_at is not None
                    else None
                ),
                min_retention_expires_at=None,
            )
        return summaries

    async def _load_cluster_context_for_targets(
        self,
        *,
        targets: Sequence[_TargetAdRow],
        baseline_start: date,
        baseline_end: date,
        current_start: date,
        current_end: date,
        cutoff_utc: datetime,
        permitted_providers: frozenset[str],
        provider_allowed_countries: Mapping[str, frozenset[str] | None],
    ) -> dict[UUID, dict[str, Any]]:
        target_ids = [t.id for t in targets]
        snap_ids = list(
            (
                await self.session.scalars(
                    select(CreativeGroupSnapshotRecord.id)
                    .join(
                        CreativeGroupSnapshotMember,
                        CreativeGroupSnapshotMember.snapshot_id
                        == CreativeGroupSnapshotRecord.id,
                    )
                    .where(
                        CreativeGroupSnapshotMember.advertisement_id.in_(target_ids),
                        CreativeGroupSnapshotRecord.algorithm_version
                        == DUPLICATE_ALGORITHM_VERSION,
                        CreativeGroupSnapshotRecord.observed_at <= cutoff_utc,
                        CreativeGroupSnapshotRecord.snapshot_date >= baseline_start,
                        CreativeGroupSnapshotRecord.snapshot_date <= current_end,
                    )
                    .distinct()
                )
            ).all()
        )

        member_seen_baseline = exists().where(
            AdTrackingSnapshot.advertisement_id == Advertisement.id,
            AdTrackingSnapshot.snapshot_date <= baseline_end,
            AdTrackingSnapshot.observed_at <= cutoff_utc,
            AdTrackingSnapshot.provider.in_(sorted(permitted_providers)),
        )

        # Load authorized snapshot members + sources across matching group snapshots
        snap_meta_rows = (
            (
                await self.session.execute(
                    select(
                        CreativeGroupSnapshotRecord.id.label("snapshot_id"),
                        CreativeGroupSnapshotRecord.snapshot_date,
                        CreativeGroupSnapshotRecord.observed_at,
                        CreativeGroupSnapshotMember.advertisement_id.label(
                            "member_ad_id"
                        ),
                        CreativeGroupSnapshotMember.ad_status,
                        AdvertisementSource.provider.label("member_provider"),
                        AdvertisementSource.retention_expires_at.label("member_expiry"),
                        member_seen_baseline.label("seen_in_baseline"),
                    )
                    .select_from(CreativeGroupSnapshotRecord)
                    .join(
                        CreativeGroupSnapshotMember,
                        CreativeGroupSnapshotMember.snapshot_id
                        == CreativeGroupSnapshotRecord.id,
                    )
                    .join(
                        Advertisement,
                        Advertisement.id
                        == CreativeGroupSnapshotMember.advertisement_id,
                    )
                    .join(
                        AdvertisementSource,
                        AdvertisementSource.advertisement_id == Advertisement.id,
                    )
                    .where(
                        CreativeGroupSnapshotRecord.id.in_(snap_ids),
                        advertisement_source_policy_predicate(
                            permitted_providers=permitted_providers,
                            evaluated_at=cutoff_utc,
                            provider_allowed_countries=provider_allowed_countries,
                        ),
                    )
                )
            ).all()
            if snap_ids
            else []
        )

        members_by_snap: dict[UUID, set[UUID]] = defaultdict(set)
        base_seen_members_by_snap: dict[UUID, set[UUID]] = defaultdict(set)
        active_by_snap: dict[UUID, set[UUID]] = defaultdict(set)
        provs_by_snap: dict[UUID, set[str]] = defaultdict(set)
        expiries_by_snap: dict[UUID, list[datetime]] = defaultdict(list)
        snap_timing: dict[UUID, tuple[date, datetime]] = {}
        target_snap_links: dict[UUID, set[UUID]] = defaultdict(set)
        target_set = set(target_ids)

        for r in snap_meta_rows:
            sid = r.snapshot_id
            snap_timing[sid] = (r.snapshot_date, _ensure_utc(r.observed_at))
            members_by_snap[sid].add(r.member_ad_id)
            if r.seen_in_baseline:
                base_seen_members_by_snap[sid].add(r.member_ad_id)
            if r.ad_status == "active":
                active_by_snap[sid].add(r.member_ad_id)
            provs_by_snap[sid].add(r.member_provider)
            if r.member_expiry is not None:
                expiries_by_snap[sid].append(_ensure_utc(r.member_expiry))
            if r.member_ad_id in target_set:
                target_snap_links[r.member_ad_id].add(sid)

        # Fallback: authorized current cluster members when ad has current_group_id
        current_group_ids = sorted(
            {t.current_group_id for t in targets if t.current_group_id is not None}
        )
        curr_members_by_group: dict[UUID, set[UUID]] = defaultdict(set)
        curr_base_seen_by_group: dict[UUID, set[UUID]] = defaultdict(set)
        curr_active_by_group: dict[UUID, set[UUID]] = defaultdict(set)
        curr_provs_by_group: dict[UUID, set[str]] = defaultdict(set)
        curr_expiries_by_group: dict[UUID, list[datetime]] = defaultdict(list)
        if current_group_ids:
            cg_rows = (
                await self.session.execute(
                    select(
                        CreativeGroupMember.group_id,
                        CreativeGroupMember.advertisement_id,
                        Advertisement.status,
                        AdvertisementSource.provider,
                        AdvertisementSource.retention_expires_at,
                        member_seen_baseline.label("seen_in_baseline"),
                    )
                    .select_from(CreativeGroupMember)
                    .join(
                        Advertisement,
                        Advertisement.id == CreativeGroupMember.advertisement_id,
                    )
                    .join(
                        AdvertisementSource,
                        AdvertisementSource.advertisement_id == Advertisement.id,
                    )
                    .where(
                        CreativeGroupMember.group_id.in_(current_group_ids),
                        CreativeGroupMember.algorithm_version
                        == DUPLICATE_ALGORITHM_VERSION,
                        advertisement_source_policy_predicate(
                            permitted_providers=permitted_providers,
                            evaluated_at=cutoff_utc,
                            provider_allowed_countries=provider_allowed_countries,
                        ),
                    )
                )
            ).all()
            for cg_row in cg_rows:
                curr_members_by_group[cg_row.group_id].add(cg_row.advertisement_id)
                if cg_row.seen_in_baseline:
                    curr_base_seen_by_group[cg_row.group_id].add(
                        cg_row.advertisement_id
                    )
                if cg_row.status == "active":
                    curr_active_by_group[cg_row.group_id].add(cg_row.advertisement_id)
                curr_provs_by_group[cg_row.group_id].add(cg_row.provider)
                if cg_row.retention_expires_at is not None:
                    curr_expiries_by_group[cg_row.group_id].append(
                        _ensure_utc(cg_row.retention_expires_at)
                    )

        result: dict[UUID, dict[str, Any]] = {}
        for t in targets:
            linked_sids = target_snap_links.get(t.id, set())
            base_cands = [
                sid
                for sid in linked_sids
                if baseline_start <= snap_timing[sid][0] <= baseline_end
                and len(members_by_snap[sid]) >= 2
            ]
            curr_cands = [
                sid
                for sid in linked_sids
                if current_start <= snap_timing[sid][0] <= current_end
                and len(members_by_snap[sid]) >= 2
            ]
            latest_base_sid = (
                max(base_cands, key=lambda sid: snap_timing[sid])
                if base_cands
                else None
            )
            latest_curr_sid = (
                max(curr_cands, key=lambda sid: snap_timing[sid])
                if curr_cands
                else None
            )

            providers: set[str] = set()
            expiries: list[datetime] = []
            snap_refs: list[str] = []

            if latest_curr_sid is not None:
                curr_members = len(members_by_snap[latest_curr_sid])
                curr_active = len(active_by_snap[latest_curr_sid])
                providers.update(provs_by_snap[latest_curr_sid])
                expiries.extend(expiries_by_snap[latest_curr_sid])
                snap_refs.append(str(latest_curr_sid))
            elif (
                t.current_group_id is not None
                and t.duplicate_evidence_status == "clustered"
                and len(curr_members_by_group.get(t.current_group_id, set())) >= 2
            ):
                curr_members = len(curr_members_by_group[t.current_group_id])
                curr_active = len(curr_active_by_group[t.current_group_id])
                providers.update(curr_provs_by_group[t.current_group_id])
                expiries.extend(curr_expiries_by_group[t.current_group_id])
            elif (
                t.duplicate_evidence_status in {"clustered", "evaluated_unique"}
                or t.creative_row_count >= 1
            ):
                curr_members = 1
                curr_active = 1 if t.status == "active" else 0
            else:
                curr_members = None  # type: ignore[assignment]
                curr_active = None  # type: ignore[assignment]

            if latest_base_sid is not None:
                base_members = len(members_by_snap[latest_base_sid])
                providers.update(provs_by_snap[latest_base_sid])
                expiries.extend(expiries_by_snap[latest_base_sid])
                snap_refs.append(str(latest_base_sid))
            elif latest_curr_sid is not None:
                base_members = max(1, len(base_seen_members_by_snap[latest_curr_sid]))
            elif (
                t.current_group_id is not None
                and t.duplicate_evidence_status == "clustered"
                and len(curr_members_by_group.get(t.current_group_id, set())) >= 2
            ):
                base_members = max(1, len(curr_base_seen_by_group[t.current_group_id]))
            elif (
                t.duplicate_evidence_status in {"clustered", "evaluated_unique"}
                or t.creative_row_count >= 1
            ):
                base_members = 1
            else:
                base_members = None  # type: ignore[assignment]

            if base_members is not None or curr_members is not None:
                result[t.id] = {
                    "baseline_members": base_members,
                    "current_members": curr_members,
                    "current_active_members": curr_active,
                    "providers": providers,
                    "min_expiry": min(expiries) if expiries else None,
                    "snapshot_ids": snap_refs,
                }
        return result


def _summarize_single_ad_windows(
    *,
    target: _TargetAdRow,
    baseline_snaps: Sequence[Any],
    current_snaps: Sequence[Any],
    baseline_start: date,
    baseline_end: date,
    current_start: date,
    current_end: date,
    min_expiry: datetime | None,
) -> tuple[_ScopedWindowSummary, _ScopedWindowSummary]:
    def _one(
        snaps: Sequence[Any], start: date, end: date, is_curr: bool
    ) -> _ScopedWindowSummary:
        if not snaps:
            return _empty_scoped_summary()
        latest = max(
            snaps,
            key=lambda r: (
                r.snapshot_date,
                _ensure_utc(r.observed_at),
                _ensure_utc(r.last_confirmed_at),
            ),
        )
        launched = (
            1
            if (
                is_curr
                and target.start_date is not None
                and start <= target.start_date <= end
            )
            else 0
        )
        return _ScopedWindowSummary(
            observed_ads=1,
            active_ads=1 if latest.status == "active" else 0,
            newly_launched_ads_7d=launched,
            ads_with_start_date_count=1 if target.start_date is not None else 0,
            observed_dates=tuple(sorted({s.snapshot_date for s in snaps})),
            providers=tuple(sorted({s.provider for s in snaps})),
            observed_scopes=tuple(sorted({s.observed_scope for s in snaps})),
            latest_confirmed_at=max(_ensure_utc(s.last_confirmed_at) for s in snaps),
            min_retention_expires_at=min_expiry,
        )

    return (
        _one(baseline_snaps, baseline_start, baseline_end, False),
        _one(current_snaps, current_start, current_end, True),
    )


def _empty_scoped_summary() -> _ScopedWindowSummary:
    return _ScopedWindowSummary(
        observed_ads=0,
        active_ads=0,
        newly_launched_ads_7d=0,
        ads_with_start_date_count=0,
        observed_dates=(),
        providers=(),
        observed_scopes=(),
        latest_confirmed_at=None,
        min_retention_expires_at=None,
    )


def _normalize_delivery_status(
    value: str,
) -> Literal["active", "inactive", "paused", "unknown"]:
    lowered = value.strip().casefold()
    if lowered in {"active", "inactive", "paused"}:
        return lowered  # type: ignore[return-value]
    return "unknown"


def _row_to_persisted_score_row(row: AdvertisementScore) -> PersistedScoreRow:
    burst = float(row.burst_index) if row.burst_index is not None else None
    scaling = float(row.scaling_score) if row.scaling_score is not None else None
    return PersistedScoreRow(
        advertisement_id=row.advertisement_id,
        platform=row.platform,
        library_id=row.library_id,
        algorithm_version=row.algorithm_version,
        config_version=row.config_version,
        scoring_status=row.scoring_status,
        burst_index=burst,
        scaling_score=scaling,
        ready_to_scale_eligible=bool(row.ready_to_scale_eligible),
        weekly_breakout_eligible=bool(row.weekly_breakout_eligible),
        evaluated_providers=tuple(str(p) for p in row.evaluated_providers),
        score_expires_at=(
            _ensure_utc(row.score_expires_at)
            if row.score_expires_at is not None
            else None
        ),
        calculated_at=_ensure_utc(row.calculated_at),
        report_cutoff=row.report_cutoff,
        window_start=row.window_start,
        window_end=row.window_end,
        context_scope_kind=row.context_scope_kind,
        context_scope_key=row.context_scope_key,
        eligibility_reasons=tuple(str(r) for r in row.eligibility_reasons),
        score_components=tuple(dict(c) for c in row.score_components),
        data_coverage=dict(row.data_coverage),
        snapshot_references=dict(row.snapshot_references),
        evidence_references=tuple(dict(e) for e in row.evidence_references),
        data_limitations=tuple(str(item) for item in row.data_limitations),
    )


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
