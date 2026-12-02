"""Modular Monolith orchestration service for Burst Index & Scaling Score."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.scoring import (
    PersistedScoreRow,
    ScoreUpsertPayload,
    ScoringCandidateRow,
    ScoringRepository,
)
from backend.app.services.analytics.domain.service import DomainAnalyzerService
from backend.app.services.analytics.duplicate.service import DuplicateDetectionService
from backend.app.services.analytics.fanpage.service import FanpageAnalyzerService
from backend.app.services.analytics.history.duration import resolve_report_date
from backend.app.services.analytics.history.exceptions import InvalidHistoryQueryError
from backend.app.services.analytics.history.service import AdGrowthHistoryService
from backend.app.services.analytics.scoring.calculator import calculate_ad_scores
from backend.app.services.analytics.scoring.exceptions import (
    InvalidScoringQueryError,
    ScoringTargetNotFoundError,
)
from backend.app.services.analytics.scoring.schemas import (
    BURST_ALGORITHM_VERSION,
    DEFAULT_SCORING_LIMITATIONS,
    SCALING_ALGORITHM_VERSION,
    AdScoringResult,
    BatchScoringResult,
    EntityScoringSummary,
    EvidenceReference,
    ScoreComponent,
    ScoringAlgorithmConfig,
    ScoringCandidateInputs,
    ScoringDataCoverage,
    TabEligibilityAssessment,
)
from backend.app.services.collector.policy import SourcePolicyRegistry

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AdScoringService:
    """Deterministic, source-policy-enforced Burst Index & Scaling Score service."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
        config: ScoringAlgorithmConfig | None = None,
        history_service: AdGrowthHistoryService | None = None,
        duplicate_service: DuplicateDetectionService | None = None,
        fanpage_service: FanpageAnalyzerService | None = None,
        domain_service: DomainAnalyzerService | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now
        self.config = config or ScoringAlgorithmConfig()
        self._history_service = history_service
        self._duplicate_service = duplicate_service
        self._fanpage_service = fanpage_service
        self._domain_service = domain_service

    def _get_history_service(self) -> AdGrowthHistoryService:
        if self._history_service is None:
            self._history_service = AdGrowthHistoryService(
                settings=self.settings,
                policy_registry=self.policy_registry,
                session_factory=self._session_factory,
                clock=self._clock,
            )
        return self._history_service

    def _get_duplicate_service(self) -> DuplicateDetectionService:
        if self._duplicate_service is None:
            self._duplicate_service = DuplicateDetectionService(
                settings=self.settings,
                policy_registry=self.policy_registry,
                session_factory=self._session_factory,
                clock=self._clock,
            )
        return self._duplicate_service

    def _get_fanpage_service(self) -> FanpageAnalyzerService:
        if self._fanpage_service is None:
            self._fanpage_service = FanpageAnalyzerService(
                settings=self.settings,
                policy_registry=self.policy_registry,
                session_factory=self._session_factory,
                clock=self._clock,
            )
        return self._fanpage_service

    def _get_domain_service(self) -> DomainAnalyzerService:
        if self._domain_service is None:
            self._domain_service = DomainAnalyzerService(
                settings=self.settings,
                policy_registry=self.policy_registry,
                session_factory=self._session_factory,
                clock=self._clock,
            )
        return self._domain_service

    async def score_advertisement(
        self,
        *,
        advertisement_id: UUID | None = None,
        platform: str = "meta",
        library_id: str | None = None,
        timezone_name: str = "UTC",
        persist: bool = True,
        as_of: datetime | None = None,
    ) -> AdScoringResult:
        """Evaluate Burst Index & Scaling Score for one authorized advertisement."""

        if advertisement_id is None and (
            not isinstance(library_id, str) or not library_id.strip()
        ):
            raise InvalidScoringQueryError()
        if not isinstance(platform, str) or not platform.strip():
            raise InvalidScoringQueryError()

        cutoff_utc, report_cutoff = self._resolve_cutoff(
            as_of=as_of, timezone_name=timezone_name
        )
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise ScoringTargetNotFoundError()
        country_map = self.policy_registry.allowed_countries_by_provider()

        plat_clean = platform.strip().casefold()
        lib_clean = library_id.strip() if isinstance(library_id, str) else None
        current_end = report_cutoff
        current_start = current_end - timedelta(days=self.config.window_days - 1)
        baseline_end = current_start - timedelta(days=1)
        baseline_start = baseline_end - timedelta(days=self.config.window_days - 1)

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = ScoringRepository(session)
                    target_id = await repo.resolve_authorized_ad_id(
                        advertisement_id=advertisement_id,
                        platform=plat_clean,
                        library_id=lib_clean,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                    )
                    if target_id is None:
                        raise ScoringTargetNotFoundError()

                    loaded = await repo.load_batch_scoring_inputs(
                        advertisement_ids=[target_id],
                        limit=1,
                        cutoff_utc=cutoff_utc,
                        report_cutoff=report_cutoff,
                        baseline_start=baseline_start,
                        baseline_end=baseline_end,
                        current_start=current_start,
                        current_end=current_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        timezone_name=timezone_name,
                    )
                    if not loaded.candidates:
                        raise ScoringTargetNotFoundError()

                    result = calculate_ad_scores(
                        _row_to_candidate_inputs(loaded.candidates[0]),
                        config=self.config,
                    )
                    if persist:
                        await repo.upsert_scores_batch(
                            [_result_to_upsert_payload(result)]
                        )
                    return result
        except (InvalidScoringQueryError, ScoringTargetNotFoundError):
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

    async def get_persisted_advertisement_score(
        self,
        *,
        advertisement_id: UUID,
        recompute_if_missing: bool = False,
        as_of: datetime | None = None,
    ) -> AdScoringResult:
        """Fetch an explainable stored score fail-closed, or recompute cleanly on demand."""

        cutoff_utc, _ = self._resolve_cutoff(as_of=as_of, timezone_name="UTC")
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise ScoringTargetNotFoundError()
        country_map = self.policy_registry.allowed_countries_by_provider()

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    existing = await ScoringRepository(session).get_authorized_score(
                        advertisement_id=advertisement_id,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        algorithm_version=self.config.algorithm_version,
                        config_version=self.config.config_version,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        if existing is not None:
            return _persisted_row_to_result(existing)
        if recompute_if_missing:
            return await self.score_advertisement(
                advertisement_id=advertisement_id, persist=True, as_of=cutoff_utc
            )
        raise ScoringTargetNotFoundError()

    async def score_advertisement_batch(
        self,
        *,
        advertisement_ids: Sequence[UUID] | None = None,
        limit: int = 100,
        timezone_name: str = "UTC",
        persist: bool = True,
        as_of: datetime | None = None,
    ) -> BatchScoringResult:
        """Deterministically evaluate and persist up to `limit` ads in O(1) queries."""

        if limit < 1 or limit > 500:
            raise InvalidScoringQueryError()

        cutoff_utc, report_cutoff = self._resolve_cutoff(
            as_of=as_of, timezone_name=timezone_name
        )
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            if persist and advertisement_ids:
                await self.invalidate_scores_for_revocation(
                    advertisement_ids=advertisement_ids,
                    as_of=cutoff_utc,
                )
            return BatchScoringResult(
                calculated_at=cutoff_utc,
                report_cutoff=report_cutoff,
                algorithm_version=self.config.algorithm_version,
                config_version=self.config.config_version,
                evaluated_count=0,
                computed_count=0,
                ineligible_count=0,
                persisted_count=0,
                results=[],
            )

        country_map = self.policy_registry.allowed_countries_by_provider()
        current_end = report_cutoff
        current_start = current_end - timedelta(days=self.config.window_days - 1)
        baseline_end = current_start - timedelta(days=1)
        baseline_start = baseline_end - timedelta(days=self.config.window_days - 1)

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = ScoringRepository(session)
                    loaded = await repo.load_batch_scoring_inputs(
                        advertisement_ids=advertisement_ids,
                        limit=limit,
                        cutoff_utc=cutoff_utc,
                        report_cutoff=report_cutoff,
                        baseline_start=baseline_start,
                        baseline_end=baseline_end,
                        current_start=current_start,
                        current_end=current_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        timezone_name=timezone_name,
                    )
                    results = [
                        calculate_ad_scores(
                            _row_to_candidate_inputs(cand), config=self.config
                        )
                        for cand in loaded.candidates
                    ]
                    persisted_count = 0
                    if persist:
                        if loaded.unauthorized_ad_ids:
                            await repo.invalidate_scores_for_ads(
                                loaded.unauthorized_ad_ids,
                                invalidated_at=cutoff_utc,
                                reason="source_unauthorized_or_expired",
                            )
                        if results:
                            persisted_count = await repo.upsert_scores_batch(
                                [_result_to_upsert_payload(r) for r in results]
                            )
        except InvalidScoringQueryError:
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        computed_count = sum(1 for r in results if r.scoring_status == "COMPUTED")
        return BatchScoringResult(
            calculated_at=cutoff_utc,
            report_cutoff=report_cutoff,
            algorithm_version=self.config.algorithm_version,
            config_version=self.config.config_version,
            evaluated_count=len(results),
            computed_count=computed_count,
            ineligible_count=len(results) - computed_count,
            persisted_count=persisted_count,
            results=results,
        )

    async def score_fanpage_ads(
        self,
        *,
        page_id_or_url_or_name: str,
        platform: str = "meta",
        limit: int = 100,
        timezone_name: str = "UTC",
        persist: bool = True,
        as_of: datetime | None = None,
    ) -> EntityScoringSummary:
        """Resolve an authorized Fanpage via FanpageAnalyzerService and score its ads."""

        if limit < 1 or limit > 500:
            raise InvalidScoringQueryError()

        cutoff_utc, report_cutoff = self._resolve_cutoff(
            as_of=as_of, timezone_name=timezone_name
        )
        page_summary = await self._get_fanpage_service().analyze_fanpage(
            page_id_or_url_or_name,
            platform=platform,
        )
        permitted = self.policy_registry.storable_providers()
        country_map = self.policy_registry.allowed_countries_by_provider()

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    ad_ids = await ScoringRepository(
                        session
                    ).resolve_authorized_ad_ids_for_page(
                        platform=page_summary.platform,
                        page_id=page_summary.page_id,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        limit=limit,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        batch = await self.score_advertisement_batch(
            advertisement_ids=ad_ids,
            limit=limit,
            timezone_name=timezone_name,
            persist=persist,
            as_of=cutoff_utc,
        )
        return _build_entity_summary(
            entity_type="fanpage",
            entity_key=f"{page_summary.platform}:{page_summary.page_id}",
            batch=batch,
            cutoff_utc=cutoff_utc,
            report_cutoff=report_cutoff,
            config=self.config,
        )

    async def score_domain_ads(
        self,
        *,
        domain_or_url: str,
        scope: Literal["registrable", "hostname"] = "registrable",
        limit: int = 100,
        timezone_name: str = "UTC",
        persist: bool = True,
        as_of: datetime | None = None,
    ) -> EntityScoringSummary:
        """Verify domain via DomainAnalyzerService and evaluate authorized ads on it."""

        if limit < 1 or limit > 500:
            raise InvalidScoringQueryError()

        cutoff_utc, report_cutoff = self._resolve_cutoff(
            as_of=as_of, timezone_name=timezone_name
        )
        analysis = await self._get_domain_service().analyze_domain(
            domain_or_url,
            scope=scope,
        )
        permitted = self.policy_registry.storable_providers()
        country_map = self.policy_registry.allowed_countries_by_provider()
        exact_hosts = (
            tuple(analysis.observed_hostnames)
            if scope == "hostname"
            else ()
        )

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    ad_ids = await ScoringRepository(
                        session
                    ).resolve_authorized_ad_ids_for_domain(
                        registrable_domain=analysis.registrable_domain,
                        exact_hostnames=exact_hosts,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        limit=limit,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        batch = await self.score_advertisement_batch(
            advertisement_ids=ad_ids,
            limit=limit,
            timezone_name=timezone_name,
            persist=persist,
            as_of=cutoff_utc,
        )
        return _build_entity_summary(
            entity_type="verified_domain",
            entity_key=analysis.registrable_domain,
            batch=batch,
            cutoff_utc=cutoff_utc,
            report_cutoff=report_cutoff,
            config=self.config,
        )

    async def score_creative_group_ads(
        self,
        *,
        group_id: UUID,
        limit: int = 100,
        timezone_name: str = "UTC",
        persist: bool = True,
        as_of: datetime | None = None,
    ) -> EntityScoringSummary:
        """Verify cluster via DuplicateDetectionService and score its member ads."""

        if limit < 1 or limit > 500:
            raise InvalidScoringQueryError()

        cutoff_utc, report_cutoff = self._resolve_cutoff(
            as_of=as_of, timezone_name=timezone_name
        )
        snapshot = await self._get_duplicate_service().get_group(group_id)
        permitted = self.policy_registry.storable_providers()
        country_map = self.policy_registry.allowed_countries_by_provider()

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    ad_ids = await ScoringRepository(
                        session
                    ).resolve_authorized_ad_ids_for_group(
                        group_id=group_id,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        limit=limit,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        batch = await self.score_advertisement_batch(
            advertisement_ids=ad_ids,
            limit=limit,
            timezone_name=timezone_name,
            persist=persist,
            as_of=cutoff_utc,
        )
        return _build_entity_summary(
            entity_type="creative_group",
            entity_key=snapshot.group_key,
            batch=batch,
            cutoff_utc=cutoff_utc,
            report_cutoff=report_cutoff,
            config=self.config,
        )

    async def invalidate_scores_for_revocation(
        self,
        *,
        advertisement_ids: Sequence[UUID] = (),
        revoked_providers: frozenset[str] = frozenset(),
        as_of: datetime | None = None,
    ) -> int:
        """Immediately fail-close persisted scores referencing revoked/expired provenance."""

        cutoff_utc, _ = self._resolve_cutoff(as_of=as_of, timezone_name="UTC")
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    return await ScoringRepository(
                        session
                    ).invalidate_stale_or_revoked_scores(
                        evaluated_at=cutoff_utc,
                        revoked_providers=revoked_providers,
                        affected_ad_ids=advertisement_ids,
                        dry_run=False,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

    def _resolve_cutoff(
        self, *, as_of: datetime | None, timezone_name: str
    ) -> tuple[datetime, date]:
        raw = as_of if as_of is not None else self._clock()
        try:
            report_date, utc_dt, _ = resolve_report_date(
                raw, timezone_name=timezone_name
            )
        except InvalidHistoryQueryError:
            raise InvalidScoringQueryError() from None
        return utc_dt, report_date


def _build_entity_summary(
    *,
    entity_type: Literal["fanpage", "verified_domain", "creative_group"],
    entity_key: str,
    batch: BatchScoringResult,
    cutoff_utc: datetime,
    report_cutoff: date,
    config: ScoringAlgorithmConfig,
) -> EntityScoringSummary:
    # Rank strictly computed ads; ineligible (None) ads are never ranked.
    computed = [r for r in batch.results if r.scoring_status == "COMPUTED"]
    computed_sorted = sorted(
        computed,
        key=lambda r: (
            r.scaling_score if r.scaling_score is not None else -1.0,
            r.burst_index if r.burst_index is not None else -1.0,
            str(r.advertisement_id),
        ),
        reverse=True,
    )
    burst_vals = [r.burst_index for r in computed if r.burst_index is not None]
    scaling_vals = [r.scaling_score for r in computed if r.scaling_score is not None]
    return EntityScoringSummary(
        entity_type=entity_type,
        entity_key=entity_key,
        calculated_at=cutoff_utc,
        report_cutoff=report_cutoff,
        algorithm_version=config.algorithm_version,
        config_version=config.config_version,
        evaluated_ads_count=batch.evaluated_count,
        computed_ads_count=len(computed),
        ready_to_scale_count=sum(1 for r in computed if r.ready_to_scale_eligible),
        weekly_breakout_count=sum(1 for r in computed if r.weekly_breakout_eligible),
        max_burst_index=max(burst_vals) if burst_vals else None,
        max_scaling_score=max(scaling_vals) if scaling_vals else None,
        top_scored_ads=computed_sorted[:20],
        data_limitations=list(DEFAULT_SCORING_LIMITATIONS),
    )


def _row_to_candidate_inputs(row: ScoringCandidateRow) -> ScoringCandidateInputs:
    return ScoringCandidateInputs(
        advertisement_id=row.advertisement_id,
        platform=row.platform,
        library_id=row.library_id,
        page_id=row.page_id,
        country_code=row.country_code,
        current_status=row.current_status,
        start_date=row.start_date,
        end_date=row.end_date,
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        duplicate_evidence_status=row.duplicate_evidence_status,
        latest_creative_count=row.latest_creative_count,
        current_creative_group_id=row.current_creative_group_id,
        authorized_providers=row.authorized_providers,
        contributing_providers=row.contributing_providers,
        source_permission_valid=row.source_permission_valid,
        min_source_retention_expires_at=row.min_source_retention_expires_at,
        calculated_at=row.calculated_at,
        report_cutoff=row.report_cutoff,
        baseline_start=row.baseline_start,
        baseline_end=row.baseline_end,
        current_start=row.current_start,
        current_end=row.current_end,
        timezone_name=row.timezone_name,
        ad_baseline_observed_dates=row.ad_baseline_observed_dates,
        ad_current_observed_dates=row.ad_current_observed_dates,
        ad_current_active_dates=row.ad_current_active_dates,
        ad_verified_active_dates=row.ad_verified_active_dates,
        ad_latest_confirmed_at=row.ad_latest_confirmed_at,
        ad_earliest_verified_observed_at=row.ad_earliest_verified_observed_at,
        context_scope_kind=row.context_scope_kind,
        context_scope_key=row.context_scope_key,
        context_baseline_observed_dates=row.context_baseline_observed_dates,
        context_current_observed_dates=row.context_current_observed_dates,
        context_latest_confirmed_at=row.context_latest_confirmed_at,
        baseline_observed_ads=row.baseline_observed_ads,
        baseline_active_ads=row.baseline_active_ads,
        current_observed_ads=row.current_observed_ads,
        current_active_ads=row.current_active_ads,
        current_newly_launched_ads_7d=row.current_newly_launched_ads_7d,
        current_ads_with_start_date_count=row.current_ads_with_start_date_count,
        baseline_cluster_ads=row.baseline_cluster_ads,
        current_cluster_ads=row.current_cluster_ads,
        current_active_cluster_ads=row.current_active_cluster_ads,
        baseline_providers=row.baseline_providers,
        current_providers=row.current_providers,
        baseline_observed_scopes=row.baseline_observed_scopes,
        current_observed_scopes=row.current_observed_scopes,
        platform_consistent=row.platform_consistent,
        evidence_references=tuple(
            EvidenceReference(
                kind=ref.kind,
                reference_id=ref.reference_id,
                provider=ref.provider,
                snapshot_date=ref.snapshot_date,
                observed_at=ref.observed_at,
                last_confirmed_at=ref.last_confirmed_at,
                observed_scope=ref.observed_scope,
                summary=ref.summary,
            )
            for ref in row.evidence_references
        ),
        snapshot_references=dict(row.snapshot_references),
    )


def _result_to_upsert_payload(result: AdScoringResult) -> ScoreUpsertPayload:
    return ScoreUpsertPayload(
        advertisement_id=result.advertisement_id,
        platform=result.platform,
        library_id=result.library_id,
        algorithm_version=result.algorithm_version,
        config_version=result.config_version,
        scoring_status=result.scoring_status,
        burst_index=result.burst_index,
        scaling_score=result.scaling_score,
        ready_to_scale_eligible=result.ready_to_scale_eligible,
        weekly_breakout_eligible=result.weekly_breakout_eligible,
        evaluated_providers=tuple(result.evaluated_providers),
        score_expires_at=result.score_expires_at,
        calculated_at=result.calculated_at,
        report_cutoff=result.report_cutoff,
        window_start=result.window_start,
        window_end=result.window_end,
        latest_confirmed_at=result.data_coverage.latest_confirmed_at,
        context_scope_kind=result.context_scope_kind,
        context_scope_key=result.context_scope_key,
        eligibility_reasons=tuple(result.eligibility_reasons),
        score_components=tuple(
            c.model_dump(mode="json") for c in result.score_components
        ),
        data_coverage=result.data_coverage.model_dump(mode="json"),
        snapshot_references=dict(result.snapshot_references),
        evidence_references=tuple(
            e.model_dump(mode="json") for e in result.evidence_references
        ),
        data_limitations=tuple(result.data_limitations),
    )


def _persisted_row_to_result(row: PersistedScoreRow) -> AdScoringResult:
    return AdScoringResult(
        advertisement_id=row.advertisement_id,
        platform=row.platform,
        library_id=row.library_id,
        burst_index=row.burst_index,
        scaling_score=row.scaling_score,
        algorithm_version=row.algorithm_version,
        burst_algorithm_version=BURST_ALGORITHM_VERSION,
        scaling_algorithm_version=SCALING_ALGORITHM_VERSION,
        config_version=row.config_version,
        calculated_at=row.calculated_at,
        report_cutoff=row.report_cutoff,
        window_start=row.window_start,
        window_end=row.window_end,
        baseline_start=row.window_start - timedelta(days=7),
        baseline_end=row.window_start - timedelta(days=1),
        context_scope_kind=row.context_scope_kind,  # type: ignore[arg-type]
        context_scope_key=row.context_scope_key,
        score_components=[
            ScoreComponent.model_validate(c) for c in row.score_components
        ],
        scoring_status=row.scoring_status,  # type: ignore[arg-type]
        eligibility_reasons=list(row.eligibility_reasons),
        ready_to_scale_eligible=row.ready_to_scale_eligible,
        weekly_breakout_eligible=row.weekly_breakout_eligible,
        tab_eligibility=TabEligibilityAssessment(
            ready_to_scale=row.ready_to_scale_eligible,
            weekly_breakout=row.weekly_breakout_eligible,
            ready_to_scale_reasons=[],
            weekly_breakout_reasons=[],
        ),
        data_coverage=ScoringDataCoverage.model_validate(row.data_coverage),
        evidence_references=[
            EvidenceReference.model_validate(e) for e in row.evidence_references
        ],
        data_limitations=list(row.data_limitations),
        evaluated_providers=list(row.evaluated_providers),
        score_expires_at=row.score_expires_at,
        snapshot_references=dict(row.snapshot_references),
    )
