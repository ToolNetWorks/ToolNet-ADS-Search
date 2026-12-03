"""Campaign Builder & Draft lifecycle services (TASK 13)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.repositories.campaign import (
    AuthorizedSourceStatus,
    CampaignSourceRepository,
    InMemoryCampaignDraftStore,
)
from backend.app.schemas.analytics import AdAnalytics
from backend.app.schemas.campaign import (
    CampaignDraftRecord,
    CampaignDraftRepositoryProtocol,
    CampaignDraftSourceRef,
    CampaignDraftStatus,
    CampaignOwnerContext,
)
from backend.app.schemas.metrics import (
    MetricComparisonContext,
    MetricScope,
    SourceMetric,
)
from backend.app.services.analytics.domain.schemas import (
    DomainAnalysisResult,
    DomainSummary,
)
from backend.app.services.analytics.domain.service import DomainAnalyzerService
from backend.app.services.analytics.duplicate.schemas import CreativeGroupSnapshot
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.analytics.estimation.arithmetic import unavailable
from backend.app.services.analytics.fanpage.schemas import (
    FanpageAnalysisResult,
    FanpageSummary,
)
from backend.app.services.analytics.fanpage.service import FanpageAnalyzerService
from backend.app.services.campaign.calibration import (
    BenchmarkCalibrationRequest,
    BenchmarkCalibrationResult,
    calibrate_benchmarks_from_observations,
)
from backend.app.services.campaign.exceptions import (
    CampaignDraftAccessDeniedError,
    CampaignDraftConflictError,
    CampaignDraftNotFoundError,
    CampaignSourceNotFoundError,
    CampaignSourceUnauthorizedError,
    InvalidCampaignPlanError,
)
from backend.app.services.campaign.export import (
    export_campaign_csv,
    export_campaign_json,
)
from backend.app.services.campaign.planner import calculate_budget_plan
from backend.app.services.campaign.schemas import (
    AdGroupAllocationOverride,
    BenchmarkSnapshotParameter,
    BudgetPlanGoalMetric,
    BudgetPlanRequest,
    BudgetPlanResult,
    CampaignDraft,
    CampaignDraftUpdate,
    CampaignExportResult,
    CampaignPlan,
    CampaignPlanInput,
    CreativeFormat,
    CustomerProductInput,
    EvidenceReferenceRecord,
    ManualSimulationAssumptions,
)
from backend.app.services.campaign.sources import (
    ExtractedCampaignContext,
    extract_from_ad_dto,
    extract_from_ad_rows,
    extract_from_creative_group_dto,
    extract_from_domain_dto,
    extract_from_fanpage_dto,
    extract_from_winning_product_dto,
    redact_plan_if_revoked,
)
from backend.app.services.campaign.templates import build_campaign_template
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.discovery.winning import WinningProduct
from backend.app.services.matching.schemas import ProductProfile
from backend.app.services.search.local_schemas import LocalSearchAd
from backend.app.services.search.schemas import AnalyzedAd

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]

_DEFAULT_GOAL_BY_OBJECTIVE: dict[str, BudgetPlanGoalMetric] = {
    "reach": "reach",
    "traffic": "clicks",
    "messages": "conversations",
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


class CampaignBuilderService:
    """Build policy-enforced Campaign Plans and Budget Simulations without live calls."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        benchmarks: BenchmarkRegistry | None = None,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
        fanpage_analyzer: FanpageAnalyzerService | None = None,
        domain_analyzer: DomainAnalyzerService | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self.benchmarks = benchmarks or BenchmarkRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now
        self._fanpage_analyzer = fanpage_analyzer
        self._domain_analyzer = domain_analyzer

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise InvalidCampaignPlanError()
        return now.astimezone(UTC)

    def plan_budget(
        self,
        request: BudgetPlanRequest,
        *,
        reference_analytics: AdAnalytics | None = None,
        reference_evidence: Sequence[SourceMetric] = (),
        retention_expires_at: datetime | None = None,
    ) -> BudgetPlanResult:
        """Pure offline budget planning for Mode A (Results->Budget) and Mode B (Budget->Results)."""

        return calculate_budget_plan(
            request,
            benchmarks=self.benchmarks,
            evaluated_at=self._now(),
            reference_analytics=reference_analytics,
            reference_evidence=reference_evidence,
            retention_expires_at=retention_expires_at,
        )

    def calibrate_benchmarks(
        self, request: BenchmarkCalibrationRequest
    ) -> BenchmarkCalibrationResult:
        """Calibrate weighted CPM/CTR/CPC/Frequency/CVR from owned campaign observations."""

        return calibrate_benchmarks_from_observations(request)

    def suggest_benchmarks(
        self,
        *,
        context: MetricComparisonContext,
        publisher_platform: str | None = None,
    ) -> dict[str, BenchmarkSnapshotParameter]:
        """Suggest verified benchmarks from active BenchmarkRegistry without inventing missing metrics."""

        now = self._now()
        resolved = self.benchmarks.suggest_active(
            context=context, evaluated_at=now, publisher_platform=publisher_platform
        )
        scope = context.metric_scope
        country = (
            "EU"
            if scope.geographic_scope == "region:EU"
            else (
                scope.geographic_scope.removeprefix("country:")
                if scope.geographic_scope.startswith("country:")
                else scope.geographic_scope
            )
        )
        out: dict[str, BenchmarkSnapshotParameter] = {}
        from decimal import Decimal

        unit_map = {
            "daily_budget": ("currency_per_day", True),
            "cpm": ("currency_per_1000_impressions", True),
            "frequency": ("ratio", False),
            "ctr": ("fraction", False),
            "conversation_rate": ("fraction", False),
            "cpc": ("currency_per_click", True),
            "cost_per_conversation": ("currency_per_conversation", True),
        }
        for kind, (bm, reason) in resolved.items():
            unit, is_money = unit_map[kind]
            curr = context.currency if is_money else None
            if bm is None:
                out[kind] = BenchmarkSnapshotParameter(
                    parameter_name=kind,  # type: ignore[arg-type]
                    classification="UNAVAILABLE",
                    unit=unit,
                    currency=curr,
                    country=country,
                    industry=scope.industry,
                    publisher_platform=publisher_platform or scope.platform,
                    campaign_objective=scope.ad_objective,
                    confidence_level="unavailable",
                    note=reason,
                )
                continue
            divisor = Decimal(100) if bm.rate_unit == "percent" else Decimal(1)
            out[kind] = BenchmarkSnapshotParameter(
                parameter_name=kind,  # type: ignore[arg-type]
                classification=bm.data_source_type,
                conversion_basis=bm.conversion_basis,
                unit=unit,
                currency=curr,
                conservative_value=(bm.conservative_value / divisor).quantize(Decimal("0.000001")),
                base_value=(bm.scenario_base / divisor).quantize(Decimal("0.000001")),
                optimistic_value=(bm.optimistic_value / divisor).quantize(Decimal("0.000001")),
                country=country,
                industry=bm.industry or scope.industry,
                publisher_platform=bm.publisher_platform or publisher_platform or scope.platform,
                campaign_objective=bm.ad_objective or scope.ad_objective,
                sample_size=bm.sample_size,
                data_source=bm.source_reference,
                confidence_level=bm.confidence_level or ("medium" if bm.verified else "low"),
                observation_period_start=bm.observation_period_start,
                observation_period_end=bm.observation_period_end,
                last_updated=bm.last_updated,
                version=bm.benchmark_version,
                configuration_version=bm.configuration_version,
                note=bm.methodology,
            )
        return out

    def reproduce_plan_from_snapshot(self, plan: CampaignPlan) -> CampaignPlan:
        """Reproduce saved calculation results strictly from stored benchmark_snapshot and inputs."""

        now = self._now()
        raw_prev = dict(plan.created_from_plan_input or {})
        raw_manual = raw_prev.get("manual_assumptions")
        manual = (
            ManualSimulationAssumptions.model_validate(raw_manual)
            if raw_manual is not None
            else None
        )
        duration_days = plan.campaign_duration_days
        has_budget = (
            plan.target_results is not None
            or plan.total_budget_input is not None
            or plan.daily_budget_input is not None
        )
        snapshot = plan.benchmark_snapshot or plan.budget_plan.benchmark_snapshot
        if not has_budget:
            return plan
        req = BudgetPlanRequest(
            mode=plan.budget_mode,
            objective=plan.objective,
            target_metric=plan.target_metric,
            target_results=plan.target_results,
            total_budget=plan.total_budget_input,
            daily_budget=plan.daily_budget_input,
            budget_input_type=plan.budget_input_type,
            currency=plan.currency,
            measurement_context=plan.budget_plan.measurement_context,
            publisher_platform=plan.publisher_platforms[0] if plan.publisher_platforms else None,
            campaign_start_date=plan.start_date,
            campaign_end_date=plan.end_date,
            campaign_duration_days=duration_days,
            manual_assumptions=manual,
            assumption_strategy=raw_prev.get("assumption_strategy", "fallback"),
            formula_version=plan.formula_version if plan.formula_version in {"campaign-planner-v1.0", "campaign-planner-v2.0"} else "campaign-planner-v2.0",  # type: ignore[arg-type]
            benchmark_snapshot=snapshot or None,
        )
        recalculated = calculate_budget_plan(
            req,
            benchmarks=self.benchmarks,
            evaluated_at=now,
            reference_analytics=(
                plan.budget_plan.analytics
                if plan.budget_plan.has_verified_evidence
                and not plan.source_redaction_applied
                else None
            ),
            retention_expires_at=plan.source_refs.earliest_retention_expires_at,
        )
        template = build_campaign_template(
            objective=plan.objective,
            publisher_platforms=plan.publisher_platforms,
            creative_format=plan.creative_format,
            target_audience=plan.target_audience,
            total_budget=recalculated.estimated_total_budget,
            campaign_duration_days=duration_days,
            currency=plan.currency,
        )
        return plan.model_copy(
            update={
                "total_budget": recalculated.estimated_total_budget,
                "daily_budget": recalculated.estimated_daily_budget,
                "budget_plan": recalculated,
                "plan_status": recalculated.plan_status,
                "missing_fields": recalculated.missing_fields,
                "scenario_breakdown": recalculated.scenario_breakdown,
                "benchmark_snapshot": recalculated.benchmark_snapshot,
                "campaign_template": template,
                "ad_group_templates": template.ad_group_templates,
            }
        )

    def build_from_ad(
        self,
        ad: AnalyzedAd | LocalSearchAd,
        *,
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Build an original campaign plan from an ADS Detail / Search ad DTO."""

        now = self._now()
        extracted = extract_from_ad_dto(
            ad, policy_registry=self.policy_registry, evaluated_at=now
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    def build_from_creative_group(
        self,
        group: CreativeGroupSnapshot,
        *,
        sample_ads: Sequence[LocalSearchAd] = (),
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Build an original campaign plan from a similar creative group DTO."""

        now = self._now()
        extracted = extract_from_creative_group_dto(
            group,
            sample_ads=sample_ads,
            policy_registry=self.policy_registry,
            evaluated_at=now,
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    def build_from_winning_product(
        self,
        product: WinningProduct,
        *,
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Build an original campaign plan from a Winning Product Discovery DTO."""

        now = self._now()
        extracted = extract_from_winning_product_dto(
            product, policy_registry=self.policy_registry, evaluated_at=now
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    def build_from_fanpage(
        self,
        fanpage: FanpageSummary | FanpageAnalysisResult,
        *,
        sample_ads: Sequence[LocalSearchAd] = (),
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Build an original campaign plan from a Fanpage Analyzer DTO."""

        now = self._now()
        extracted = extract_from_fanpage_dto(
            fanpage,
            sample_ads=sample_ads,
            policy_registry=self.policy_registry,
            evaluated_at=now,
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    def build_from_domain(
        self,
        domain: DomainSummary | DomainAnalysisResult,
        *,
        sample_ads: Sequence[LocalSearchAd] = (),
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Build an original campaign plan from a Domain Analyzer DTO."""

        now = self._now()
        extracted = extract_from_domain_dto(
            domain,
            sample_ads=sample_ads,
            policy_registry=self.policy_registry,
            evaluated_at=now,
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    def build_from_product_input(
        self,
        product_input: CustomerProductInput,
        *,
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Build a campaign plan solely from customer-provided product details."""

        now = self._now()
        merged_input = (plan_input or CampaignPlanInput()).model_copy(
            update={"product_input": product_input}
        )
        return self._assemble_plan(
            plan_input=merged_input,
            extracted=None,
            now=now,
        )

    async def build_from_advertisement_id(
        self,
        *,
        advertisement_id: UUID | None = None,
        platform: str = "meta",
        library_id: str | None = None,
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Load an authorized local advertisement from PostgreSQL without calling Gateway."""

        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise CampaignSourceUnauthorizedError()
        if advertisement_id is None and (library_id is None or not library_id.strip()):
            raise InvalidCampaignPlanError()

        now = self._now()
        resolved_input = plan_input or CampaignPlanInput()
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    row = await CampaignSourceRepository(session).load_authorized_ad(
                        advertisement_id=advertisement_id,
                        platform=platform,
                        library_id=library_id,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now,
                        benchmark_fingerprint=self.benchmarks.fingerprint,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        if row is None:
            raise CampaignSourceNotFoundError()
        extracted = extract_from_ad_rows(
            origin="advertisement",
            ads=(row,),
            policy_registry=self.policy_registry,
            evaluated_at=now,
            extra_limitations=(
                "Public advertisement reference only; competitor Campaign, Ad Set, targeting, and configured budget are unknown.",
            ),
        )
        return self._assemble_plan(
            plan_input=resolved_input, extracted=extracted, now=now
        )

    async def build_from_creative_group_id(
        self,
        *,
        group_id: UUID,
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Load an authorized creative group from PostgreSQL without calling Gateway."""

        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise CampaignSourceUnauthorizedError()

        now = self._now()
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    grp = await CampaignSourceRepository(
                        session
                    ).load_authorized_creative_group(
                        group_id=group_id,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now,
                        benchmark_fingerprint=self.benchmarks.fingerprint,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        if grp is None:
            raise CampaignSourceNotFoundError()
        extracted = extract_from_ad_rows(
            origin="creative_group",
            ads=grp.ads,
            policy_registry=self.policy_registry,
            evaluated_at=now,
            creative_group_id=grp.group_id,
            extra_evidence_refs=(
                EvidenceReferenceRecord(
                    reference_type="creative_group",
                    reference_id=str(grp.group_id),
                    detail=f"{grp.classification}; authorized_members={len(grp.ads)}",
                ),
            ),
            extra_limitations=(
                "Creative group reflects observed authorized local ads only; never proves Ad Set count or competitor budget.",
            ),
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    async def build_from_winning_product_key(
        self,
        *,
        product_key: str,
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Load verified Winning Product evidence from PostgreSQL without calling Gateway."""

        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise CampaignSourceUnauthorizedError()
        if len(product_key) != 64:
            raise InvalidCampaignPlanError()

        now = self._now()
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    row = await CampaignSourceRepository(
                        session
                    ).load_authorized_winning_product(
                        product_key=product_key,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now,
                        benchmark_fingerprint=self.benchmarks.fingerprint,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        if row is None:
            raise CampaignSourceNotFoundError()
        profile = (
            ProductProfile.model_validate(
                min(row.profiles, key=lambda val: str(sorted(val.items())))
            )
            if row.profiles
            else None
        )
        extracted = extract_from_ad_rows(
            origin="winning_product",
            ads=row.ads,
            policy_registry=self.policy_registry,
            evaluated_at=now,
            product_group_key=row.product_key,
            product_profile=profile,
            extra_evidence_refs=(
                EvidenceReferenceRecord(
                    reference_type="winning_product",
                    reference_id=row.product_key,
                    detail=f"verified_product_ads={len(row.ads)}",
                ),
            ),
            extra_limitations=(
                "Winning Product signal reflects observed local ad activity only; never guarantees sales, profit, or ROAS.",
            ),
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    async def build_from_fanpage_lookup(
        self,
        query: str,
        *,
        platform: str = "meta",
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Build a plan from Fanpage Analyzer local PostgreSQL data only."""

        if not self.policy_registry.storable_providers():
            raise CampaignSourceUnauthorizedError()
        analyzer = self._fanpage_analyzer or FanpageAnalyzerService(
            settings=self.settings,
            policy_registry=self.policy_registry,
            session_factory=self._session_factory,
            clock=self._clock,
        )
        analysis = await analyzer.analyze_fanpage(query, platform=platform)
        now = self._now()
        permitted = self.policy_registry.storable_providers()
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    ads = await CampaignSourceRepository(
                        session
                    ).load_authorized_ads_for_fanpage(
                        platform=analysis.platform,
                        page_id=analysis.page_id,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now,
                        benchmark_fingerprint=self.benchmarks.fingerprint,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None
        extracted = extract_from_ad_rows(
            origin="fanpage",
            ads=ads,
            policy_registry=self.policy_registry,
            evaluated_at=now,
            fanpage_identity=(analysis.platform, analysis.page_id),
            extra_evidence_refs=(
                EvidenceReferenceRecord(
                    reference_type="fanpage",
                    reference_id=f"{analysis.platform}:{analysis.page_id}",
                    detail=f"observed_ads={analysis.total_observed_ads}; public page reference only",
                ),
            ),
            extra_limitations=(
                "Public Fanpage observations only; never accesses competitor private targeting, Ad Sets, or budgets.",
            ),
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    async def build_from_domain_lookup(
        self,
        domain_or_url: str,
        *,
        scope: Literal["registrable", "hostname"] = "registrable",
        plan_input: CampaignPlanInput | None = None,
    ) -> CampaignPlan:
        """Build a plan from Domain Analyzer local PostgreSQL data only."""

        if not self.policy_registry.storable_providers():
            raise CampaignSourceUnauthorizedError()
        analyzer = self._domain_analyzer or DomainAnalyzerService(
            settings=self.settings,
            policy_registry=self.policy_registry,
            session_factory=self._session_factory,
            clock=self._clock,
        )
        analysis = await analyzer.analyze_domain(domain_or_url, scope=scope)
        now = self._now()
        permitted = self.policy_registry.storable_providers()
        country_map = self.policy_registry.allowed_countries_by_provider()
        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    ads = await CampaignSourceRepository(
                        session
                    ).load_authorized_ads_for_domain(
                        registrable_domain=analysis.registrable_domain,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=now,
                        benchmark_fingerprint=self.benchmarks.fingerprint,
                    )
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None
        extracted = extract_from_ad_rows(
            origin="domain",
            ads=ads,
            policy_registry=self.policy_registry,
            evaluated_at=now,
            registrable_domain=analysis.registrable_domain,
            extra_evidence_refs=(
                EvidenceReferenceRecord(
                    reference_type="domain",
                    reference_id=analysis.registrable_domain,
                    detail=f"observed_ads={analysis.total_observed_ads}; shared domain never implies shared ownership",
                ),
            ),
            extra_limitations=(
                "Public verified domain references only; shared domains never prove shared Fanpage ownership or private ad settings.",
            ),
        )
        return self._assemble_plan(
            plan_input=plan_input or CampaignPlanInput(),
            extracted=extracted,
            now=now,
        )

    def revalidate_plan(self, plan: CampaignPlan) -> CampaignPlan:
        """Synchronously recheck SourcePolicyRegistry and retention timestamps on a plan."""

        return redact_plan_if_revoked(
            plan,
            policy_registry=self.policy_registry,
            benchmarks=self.benchmarks,
            evaluated_at=self._now(),
        )

    async def revalidate_plan_async(
        self, plan: CampaignPlan, *, check_db: bool = False
    ) -> CampaignPlan:
        """Recheck SourcePolicyRegistry and optionally PostgreSQL authorization status."""

        now = self._now()
        db_statuses: dict[UUID, AuthorizedSourceStatus] | None = None
        db_wp_valid: bool | None = None

        if check_db and plan.source_refs.advertisement_ids:
            permitted = self.policy_registry.storable_providers()
            country_map = self.policy_registry.allowed_countries_by_provider()
            try:
                async with asyncio.timeout(self.settings.search_db_query_timeout):
                    async with self._session_factory() as session:
                        repo = CampaignSourceRepository(session)
                        db_statuses = await repo.check_authorized_ad_statuses(
                            advertisement_ids=plan.source_refs.advertisement_ids,
                            permitted_providers=permitted,
                            provider_allowed_countries=country_map,
                            evaluated_at=now,
                        )
                        if (
                            plan.source_origin == "winning_product"
                            and plan.source_refs.product_group_key is not None
                        ):
                            db_wp_valid = await repo.check_winning_product_authorized(
                                product_key=plan.source_refs.product_group_key,
                                advertisement_ids=plan.source_refs.advertisement_ids,
                                permitted_providers=permitted,
                                provider_allowed_countries=country_map,
                                evaluated_at=now,
                            )
            except (TimeoutError, SQLAlchemyError):
                raise DatabaseError() from None

        return redact_plan_if_revoked(
            plan,
            policy_registry=self.policy_registry,
            benchmarks=self.benchmarks,
            evaluated_at=now,
            db_ad_statuses=db_statuses,
            db_winning_product_valid=db_wp_valid,
        )

    def export_plan_json(self, plan: CampaignPlan) -> CampaignExportResult:
        safe_plan = self.revalidate_plan(plan)
        return export_campaign_json(safe_plan, exported_at=self._now())

    def export_plan_csv(self, plan: CampaignPlan) -> CampaignExportResult:
        safe_plan = self.revalidate_plan(plan)
        return export_campaign_csv(safe_plan, exported_at=self._now())

    def _assemble_plan(
        self,
        *,
        plan_input: CampaignPlanInput,
        extracted: ExtractedCampaignContext | None,
        now: datetime,
    ) -> CampaignPlan:
        objective = plan_input.objective
        target_metric: BudgetPlanGoalMetric = (
            plan_input.target_metric or _DEFAULT_GOAL_BY_OBJECTIVE[objective]
        )

        # Resolve geographic scope & country without combining EU reach into non-EU scopes.
        if plan_input.geographic_scope is not None:
            geo_scope = plan_input.geographic_scope
            if plan_input.country_code is not None:
                country_code: str | None = plan_input.country_code
            elif geo_scope == "region:EU":
                country_code = "EU"
            elif geo_scope.startswith("country:"):
                country_code = geo_scope.removeprefix("country:")
            else:
                country_code = None
        elif plan_input.country_code is not None:
            country_code = plan_input.country_code
            geo_scope = "region:EU" if country_code == "EU" else f"country:{country_code}"
        elif extracted is not None and extracted.suggested_country_code is not None:
            country_code = extracted.suggested_country_code
            geo_scope = (
                "region:EU" if country_code == "EU" else f"country:{country_code}"
            )
        elif (
            extracted is not None
            and extracted.reference_analytics is not None
            and extracted.reference_analytics.comparison_context is not None
        ):
            geo_scope = extracted.reference_analytics.comparison_context.metric_scope.geographic_scope
            country_code = (
                "EU"
                if geo_scope == "region:EU"
                else (geo_scope.removeprefix("country:") if geo_scope.startswith("country:") else None)
            )
        else:
            country_code = self.settings.default_country.upper()
            geo_scope = f"country:{country_code}"

        creative_format: CreativeFormat = plan_input.creative_format
        if (
            "creative_format" not in plan_input.model_fields_set
            and extracted is not None
            and extracted.suggested_creative_format is not None
        ):
            creative_format = extracted.suggested_creative_format

        platform_name = plan_input.platform
        if (
            "platform" not in plan_input.model_fields_set
            and extracted is not None
            and extracted.suggested_platform is not None
        ):
            platform_name = extracted.suggested_platform

        publisher_platforms = plan_input.publisher_platforms
        if (
            "publisher_platforms" not in plan_input.model_fields_set
            and extracted is not None
            and extracted.suggested_publisher_platforms
        ):
            publisher_platforms = extracted.suggested_publisher_platforms

        industry = plan_input.industry
        if industry is None and extracted is not None and extracted.suggested_industry is not None:
            industry = extracted.suggested_industry
        if (
            industry is None
            and plan_input.product_input is not None
            and plan_input.product_input.category is not None
        ):
            industry = plan_input.product_input.category

        duration_days = _resolve_duration_days(plan_input)
        ref_ctx = (
            extracted.reference_analytics.comparison_context
            if extracted is not None and extracted.reference_analytics is not None
            else None
        )
        matching_evidence_metric = (
            next(
                (
                    ev
                    for ev in extracted.reference_evidence
                    if ev.metric_scope.geographic_scope == geo_scope
                    and ev.metric_scope.platform == plan_input.platform
                    and ev.metric_scope.period_start is not None
                    and ev.metric_scope.period_end is not None
                    and (ev.currency is None or ev.currency == plan_input.currency)
                ),
                None,
            )
            if extracted is not None
            else None
        )
        source_provider = (
            plan_input.source_provider
            or (ref_ctx.source_provider if ref_ctx is not None else None)
            or (
                matching_evidence_metric.source_provider
                if matching_evidence_metric is not None
                else None
            )
            or (
                extracted.source_refs.providers[0]
                if extracted is not None and extracted.source_refs.providers
                else "manual_planner"
            )
        )
        if plan_input.measurement_period_start is not None and plan_input.measurement_period_end is not None:
            m_start = plan_input.measurement_period_start
            m_end = plan_input.measurement_period_end
        elif ref_ctx is not None and ref_ctx.metric_scope.period_start is not None and ref_ctx.metric_scope.period_end is not None:
            m_start = ref_ctx.metric_scope.period_start
            m_end = ref_ctx.metric_scope.period_end
        elif (
            matching_evidence_metric is not None
            and matching_evidence_metric.metric_scope.period_start is not None
            and matching_evidence_metric.metric_scope.period_end is not None
        ):
            m_start = matching_evidence_metric.metric_scope.period_start
            m_end = matching_evidence_metric.metric_scope.period_end
        elif plan_input.start_date is not None and plan_input.end_date is not None:
            m_start = plan_input.start_date
            m_end = plan_input.end_date
        else:
            m_end = now.date()
            m_start = m_end - timedelta(days=duration_days - 1)

        media_for_scope: Literal["image", "video", "mixed"] | None = (
            "mixed"
            if creative_format == "carousel"
            else creative_format  # type: ignore[assignment]
        )
        measurement_context = MetricComparisonContext(
            source_provider=source_provider,
            metric_scope=MetricScope(
                geographic_scope=geo_scope,
                platform=platform_name,
                media_type=media_for_scope,
                period_start=m_start,
                period_end=m_end,
                industry=industry,
                ad_objective=plan_input.ad_objective_label,
            ),
            currency=plan_input.currency,
        )

        has_budget_input = (
            plan_input.target_results is not None
            or plan_input.total_budget is not None
            or plan_input.daily_budget is not None
        )
        if has_budget_input:
            budget_req = BudgetPlanRequest(
                mode=plan_input.budget_mode,
                objective=objective,
                target_metric=target_metric,
                target_results=plan_input.target_results,
                total_budget=plan_input.total_budget,
                daily_budget=plan_input.daily_budget,
                budget_input_type=plan_input.budget_input_type,
                currency=plan_input.currency,
                measurement_context=measurement_context,
                publisher_platform=publisher_platforms[0] if publisher_platforms else None,
                campaign_start_date=plan_input.start_date,
                campaign_end_date=plan_input.end_date,
                campaign_duration_days=duration_days,
                manual_assumptions=plan_input.manual_assumptions,
                assumption_strategy=plan_input.assumption_strategy,
                formula_version=plan_input.formula_version,
            )
            budget_plan = calculate_budget_plan(
                budget_req,
                benchmarks=self.benchmarks,
                evaluated_at=now,
                reference_analytics=extracted.reference_analytics
                if extracted is not None
                else None,
                reference_evidence=extracted.reference_evidence
                if extracted is not None
                else (),
                retention_expires_at=extracted.retention_expires_at
                if extracted is not None
                else None,
            )
        else:
            budget_plan = _empty_budget_plan(
                plan_input=plan_input,
                objective=objective,
                target_metric=target_metric,
                duration_days=duration_days,
                measurement_context=measurement_context,
                benchmarks=self.benchmarks,
                now=now,
            )

        template = build_campaign_template(
            objective=objective,
            publisher_platforms=publisher_platforms,
            creative_format=creative_format,
            target_audience=plan_input.target_audience,
            total_budget=budget_plan.estimated_total_budget,
            campaign_duration_days=duration_days,
            currency=plan_input.currency,
            allocation_overrides=plan_input.ad_group_allocations,
        )

        plan_name = plan_input.plan_name
        if plan_name is None:
            if plan_input.product_input is not None:
                plan_name = f"Campaign Plan — {plan_input.product_input.product_name}"
            elif extracted is not None and extracted.product_profile is not None and extracted.product_profile.name:
                plan_name = f"Campaign Plan — {extracted.product_profile.name}"
            else:
                plan_name = f"Campaign Plan — {objective.capitalize()}"

        ev_refs = list(extracted.evidence_references) if extracted is not None else []
        for bm_ver in budget_plan.benchmark_versions:
            ev_refs.append(
                EvidenceReferenceRecord(
                    reference_type="benchmark",
                    reference_id=bm_ver,
                    detail="Verified system benchmark",
                )
            )
        if plan_input.product_input is not None:
            ev_refs.append(
                EvidenceReferenceRecord(
                    reference_type="user_input",
                    reference_id="customer_product_input",
                    detail=plan_input.product_input.product_name,
                )
            )
        if budget_plan.has_user_assumptions:
            ev_refs.append(
                EvidenceReferenceRecord(
                    reference_type="user_input",
                    reference_id="manual_simulation_assumptions",
                    detail="User-supplied simulation assumptions (not persisted as verified benchmark).",
                )
            )

        extra_lims = extracted.extra_limitations if extracted is not None else ()
        all_limitations = tuple(
            dict.fromkeys(
                budget_plan.data_limitations
                + extra_lims
                + (
                    "Generated campaign structure is a suggested ToolNet plan; it does not auto-launch ads or reveal competitor private settings.",
                )
            )
        )
        all_assumptions = tuple(
            dict.fromkeys(
                budget_plan.assumptions
                + (extracted.extra_assumptions if extracted is not None else ())
            )
        )
        source_refs = (
            extracted.source_refs
            if extracted is not None
            else CampaignDraftSourceRef(origin="manual_product")
        )
        return CampaignPlan(
            plan_name=plan_name,
            objective=objective,
            country_code=country_code,
            geographic_scope=geo_scope,
            platform=platform_name,
            publisher_platforms=publisher_platforms,
            currency=plan_input.currency,
            target_audience=plan_input.target_audience,
            creative_format=creative_format,
            start_date=plan_input.start_date,
            end_date=plan_input.end_date,
            campaign_duration_days=duration_days,
            budget_mode=plan_input.budget_mode,
            target_metric=target_metric,
            target_results=plan_input.target_results,
            total_budget_input=plan_input.total_budget,
            daily_budget_input=plan_input.daily_budget,
            budget_input_type=budget_plan.budget_input_type,
            total_budget=budget_plan.estimated_total_budget,
            daily_budget=budget_plan.estimated_daily_budget,
            plan_status=budget_plan.plan_status,
            missing_fields=budget_plan.missing_fields,
            scenario_breakdown=budget_plan.scenario_breakdown,
            benchmark_snapshot=budget_plan.benchmark_snapshot,
            formula_version=budget_plan.formula_version,
            budget_plan=budget_plan,
            campaign_template=template,
            ad_group_templates=template.ad_group_templates,
            source_origin=source_refs.origin,
            source_refs=source_refs,
            product_input=plan_input.product_input,
            product_profile=extracted.product_profile if extracted is not None else None,
            creative_references=extracted.creative_references if extracted is not None else (),
            reference_ad_copy=extracted.reference_ad_copy if extracted is not None else (),
            editable_copy=plan_input.editable_copy,
            evidence_references=tuple(ev_refs),
            benchmark_version=budget_plan.benchmark_versions,
            assumptions=all_assumptions,
            data_limitations=all_limitations,
            created_from_plan_input=plan_input.model_dump(mode="json"),
        )


class CampaignDraftService:
    """Tenant-isolated, entitlement-checked Campaign Draft lifecycle and export."""

    def __init__(
        self,
        *,
        builder: CampaignBuilderService | None = None,
        draft_store: CampaignDraftRepositoryProtocol | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.builder = builder or CampaignBuilderService()
        self._draft_store: CampaignDraftRepositoryProtocol = (
            draft_store or InMemoryCampaignDraftStore()
        )
        self._clock = clock or self.builder._clock

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise InvalidCampaignPlanError()
        return now.astimezone(UTC)

    @staticmethod
    def _require_builder_entitlement(
        owner: CampaignOwnerContext, *, uses_competitor_refs: bool = False
    ) -> None:
        if not owner.entitlements.can_use_campaign_builder:
            raise CampaignDraftAccessDeniedError()
        if uses_competitor_refs and not owner.entitlements.can_use_competitor_references:
            raise CampaignDraftAccessDeniedError()

    async def create_draft(
        self,
        *,
        owner: CampaignOwnerContext,
        plan: CampaignPlan,
        status: CampaignDraftStatus = "draft",
        check_db_revocation: bool = False,
    ) -> CampaignDraft:
        """Create a tenant-owned campaign draft; rejects unowned or unauthorized plans."""

        self._require_builder_entitlement(
            owner, uses_competitor_refs=plan.source_origin != "manual_product"
        )
        existing_count = await self._draft_store.count_by_owner(
            tenant_id=owner.tenant_id, owner_user_id=owner.user_id
        )
        max_drafts = owner.entitlements.max_saved_drafts
        if max_drafts is not None and existing_count >= max_drafts:
            raise CampaignDraftAccessDeniedError()

        safe_plan = await self.builder.revalidate_plan_async(
            plan, check_db=check_db_revocation
        )
        now = self._now()
        record = CampaignDraftRecord(
            draft_id=uuid4(),
            tenant_id=owner.tenant_id,
            owner_user_id=owner.user_id,
            version=1,
            status=status,
            plan_payload=safe_plan.model_dump(mode="json"),
            source_refs=safe_plan.source_refs,
            copied_from_draft_id=None,
            created_at=now,
            updated_at=now,
        )
        saved = await self._draft_store.create(record)
        return _record_to_draft(saved, safe_plan)

    async def get_draft(
        self,
        *,
        owner: CampaignOwnerContext,
        draft_id: UUID,
        check_db_revocation: bool = False,
    ) -> CampaignDraft:
        """Retrieve an owner's draft with live source-policy & retention redaction."""

        self._require_builder_entitlement(owner)
        record = await self._draft_store.get_for_owner(
            draft_id=draft_id, tenant_id=owner.tenant_id, owner_user_id=owner.user_id
        )
        if record is None:
            raise CampaignDraftNotFoundError()
        plan = CampaignPlan.model_validate(record.plan_payload)
        safe_plan = await self.builder.revalidate_plan_async(
            plan, check_db=check_db_revocation
        )
        return _record_to_draft(record, safe_plan)

    async def list_drafts(
        self,
        *,
        owner: CampaignOwnerContext,
        limit: int = 20,
        offset: int = 0,
        check_db_revocation: bool = False,
    ) -> tuple[CampaignDraft, ...]:
        """List drafts owned strictly by ``(owner.tenant_id, owner.user_id)``."""

        self._require_builder_entitlement(owner)
        if not 1 <= limit <= 100 or offset < 0:
            raise InvalidCampaignPlanError()
        records = await self._draft_store.list_for_owner(
            tenant_id=owner.tenant_id,
            owner_user_id=owner.user_id,
            limit=limit,
            offset=offset,
        )
        drafts: list[CampaignDraft] = []
        for record in records:
            plan = CampaignPlan.model_validate(record.plan_payload)
            safe_plan = await self.builder.revalidate_plan_async(
                plan, check_db=check_db_revocation
            )
            drafts.append(_record_to_draft(record, safe_plan))
        return tuple(drafts)

    async def update_draft(
        self,
        *,
        owner: CampaignOwnerContext,
        draft_id: UUID,
        update: CampaignDraftUpdate,
        expected_version: int,
        check_db_revocation: bool = False,
    ) -> CampaignDraft:
        """Edit an owner's campaign draft and deterministically recalculate budgets/templates."""

        self._require_builder_entitlement(owner)
        record = await self._draft_store.get_for_owner(
            draft_id=draft_id, tenant_id=owner.tenant_id, owner_user_id=owner.user_id
        )
        if record is None:
            raise CampaignDraftNotFoundError()
        if record.version != expected_version:
            raise CampaignDraftConflictError()

        base_plan = await self.builder.revalidate_plan_async(
            CampaignPlan.model_validate(record.plan_payload),
            check_db=check_db_revocation,
        )
        rebuilt_plan = _apply_plan_update(
            builder=self.builder, base_plan=base_plan, update=update, now=self._now()
        )
        now = self._now()
        updated_record = CampaignDraftRecord(
            draft_id=record.draft_id,
            tenant_id=record.tenant_id,
            owner_user_id=record.owner_user_id,
            version=record.version + 1,
            status=update.status or record.status,
            plan_payload=rebuilt_plan.model_dump(mode="json"),
            source_refs=rebuilt_plan.source_refs,
            copied_from_draft_id=record.copied_from_draft_id,
            created_at=record.created_at,
            updated_at=now,
        )
        try:
            saved = await self._draft_store.update_for_owner(
                updated_record, expected_version=expected_version
            )
        except ValueError:
            raise CampaignDraftConflictError() from None
        except KeyError:
            raise CampaignDraftNotFoundError() from None
        return _record_to_draft(saved, rebuilt_plan)

    async def duplicate_draft(
        self,
        *,
        owner: CampaignOwnerContext,
        draft_id: UUID,
        new_plan_name: str | None = None,
        check_db_revocation: bool = False,
    ) -> CampaignDraft:
        """Clone an owner's campaign draft after revalidating/redacting sources."""

        existing = await self.get_draft(
            owner=owner, draft_id=draft_id, check_db_revocation=check_db_revocation
        )
        self._require_builder_entitlement(
            owner, uses_competitor_refs=existing.plan.source_origin != "manual_product"
        )
        existing_count = await self._draft_store.count_by_owner(
            tenant_id=owner.tenant_id, owner_user_id=owner.user_id
        )
        max_drafts = owner.entitlements.max_saved_drafts
        if max_drafts is not None and existing_count >= max_drafts:
            raise CampaignDraftAccessDeniedError()

        cloned_plan = existing.plan
        if new_plan_name is not None and new_plan_name.strip():
            cloned_plan = cloned_plan.model_copy(
                update={"plan_name": new_plan_name.strip()}
            )
        now = self._now()
        record = CampaignDraftRecord(
            draft_id=uuid4(),
            tenant_id=owner.tenant_id,
            owner_user_id=owner.user_id,
            version=1,
            status="draft",
            plan_payload=cloned_plan.model_dump(mode="json"),
            source_refs=cloned_plan.source_refs,
            copied_from_draft_id=existing.draft_id,
            created_at=now,
            updated_at=now,
        )
        saved = await self._draft_store.create(record)
        return _record_to_draft(saved, cloned_plan)

    async def delete_draft(
        self, *, owner: CampaignOwnerContext, draft_id: UUID
    ) -> None:
        self._require_builder_entitlement(owner)
        deleted = await self._draft_store.delete_for_owner(
            draft_id=draft_id, tenant_id=owner.tenant_id, owner_user_id=owner.user_id
        )
        if not deleted:
            raise CampaignDraftNotFoundError()

    async def export_draft(
        self,
        *,
        owner: CampaignOwnerContext,
        draft_id: UUID,
        export_format: Literal["json", "csv"],
        check_db_revocation: bool = False,
    ) -> CampaignExportResult:
        """Export an owner's campaign draft in JSON or CSV with source redaction applied."""

        if not owner.entitlements.can_export_campaign_plan:
            raise CampaignDraftAccessDeniedError()
        draft = await self.get_draft(
            owner=owner, draft_id=draft_id, check_db_revocation=check_db_revocation
        )
        now = self._now()
        if export_format == "json":
            return export_campaign_json(draft.plan, draft=draft, exported_at=now)
        return export_campaign_csv(draft.plan, draft=draft, exported_at=now)

    async def reproduce_draft(
        self,
        *,
        owner: CampaignOwnerContext,
        draft_id: UUID,
        check_db_revocation: bool = False,
    ) -> CampaignDraft:
        """Deterministically recompute a saved draft purely from its stored benchmark snapshot."""

        existing = await self.get_draft(
            owner=owner, draft_id=draft_id, check_db_revocation=check_db_revocation
        )
        reproduced = self.builder.reproduce_plan_from_snapshot(existing.plan)
        return CampaignDraft(
            draft_id=existing.draft_id,
            tenant_id=existing.tenant_id,
            owner_user_id=existing.owner_user_id,
            version=existing.version,
            status=existing.status,
            plan=reproduced,
            copied_from_draft_id=existing.copied_from_draft_id,
            created_at=existing.created_at,
            updated_at=existing.updated_at,
        )


def _resolve_duration_days(plan_input: CampaignPlanInput) -> int:
    if plan_input.start_date is not None and plan_input.end_date is not None:
        return (plan_input.end_date - plan_input.start_date).days + 1
    if plan_input.campaign_duration_days is not None:
        return plan_input.campaign_duration_days
    if (
        plan_input.measurement_period_start is not None
        and plan_input.measurement_period_end is not None
    ):
        return (
            plan_input.measurement_period_end - plan_input.measurement_period_start
        ).days + 1
    return 7


def _empty_budget_plan(
    *,
    plan_input: CampaignPlanInput,
    objective: Literal["reach", "traffic", "messages"],
    target_metric: BudgetPlanGoalMetric,
    duration_days: int,
    measurement_context: MetricComparisonContext,
    benchmarks: BenchmarkRegistry,
    now: datetime,
) -> BudgetPlanResult:
    target_unit = {
        "reach": "people",
        "impressions": "impressions",
        "clicks": "clicks",
        "conversations": "conversations",
    }[target_metric]
    reason = "missing_budget_target_or_amount"
    return BudgetPlanResult(
        mode=plan_input.budget_mode,
        objective=objective,
        target_metric=target_metric,
        currency=plan_input.currency,
        campaign_duration_days=duration_days,
        measurement_context=measurement_context,
        estimated_total_budget=unavailable(
            reason, unit="currency", currency=plan_input.currency
        ),
        estimated_daily_budget=unavailable(
            reason, unit="currency_per_day", currency=plan_input.currency
        ),
        expected_results=unavailable(reason, unit=target_unit),
        analytics=AdAnalytics(
            comparison_context=measurement_context,
            updated_at=now,
            benchmark_fingerprint=benchmarks.fingerprint,
        ),
        parameter_provenance=(),
        benchmark_fingerprint=benchmarks.fingerprint,
        data_limitations=(
            "Provide positive target_results (Mode A) or positive total_budget (Mode B) to simulate budget and results.",
        ),
    )


def _apply_plan_update(
    *,
    builder: CampaignBuilderService,
    base_plan: CampaignPlan,
    update: CampaignDraftUpdate,
    now: datetime,
) -> CampaignPlan:
    raw_prev: dict[str, Any] = dict(base_plan.created_from_plan_input or {})
    if update.clear_manual_assumptions:
        raw_prev["manual_assumptions"] = None
    elif update.manual_assumptions is not None:
        raw_prev["manual_assumptions"] = update.manual_assumptions.model_dump(
            mode="json"
        )

    budget_mode = update.budget_mode or base_plan.budget_mode
    target_results = (
        update.target_results
        if update.target_results is not None
        else (None if budget_mode == "budget_to_results" else base_plan.target_results)
    )
    if update.daily_budget is not None:
        daily_budget = update.daily_budget
        total_budget = None
    elif update.total_budget is not None:
        total_budget = update.total_budget
        daily_budget = None
    elif budget_mode == "results_to_budget":
        total_budget = None
        daily_budget = None
    else:
        total_budget = base_plan.total_budget_input
        daily_budget = base_plan.daily_budget_input

    if update.geographic_scope is not None:
        geo_scope = update.geographic_scope
        country_code = update.country_code
    elif update.country_code is not None:
        country_code = update.country_code
        geo_scope = "region:EU" if country_code == "EU" else f"country:{country_code}"
    else:
        country_code = base_plan.country_code
        geo_scope = base_plan.geographic_scope

    raw_manual = raw_prev.get("manual_assumptions")
    manual_assumptions = (
        ManualSimulationAssumptions.model_validate(raw_manual)
        if raw_manual is not None
        else None
    )
    if update.ad_group_allocations is not None:
        allocations = update.ad_group_allocations
    else:
        allocations = tuple(
            AdGroupAllocationOverride.model_validate(item)
            for item in raw_prev.get("ad_group_allocations", ())
        )

    scope = base_plan.budget_plan.measurement_context.metric_scope
    merged_input = CampaignPlanInput(
        plan_name=update.plan_name or base_plan.plan_name,
        objective=update.objective or base_plan.objective,
        country_code=country_code,
        geographic_scope=geo_scope,
        platform=update.platform or base_plan.platform,
        publisher_platforms=update.publisher_platforms or base_plan.publisher_platforms,
        currency=update.currency or base_plan.currency,
        target_audience=update.target_audience or base_plan.target_audience,
        creative_format=update.creative_format or base_plan.creative_format,
        start_date=update.start_date if update.start_date is not None else base_plan.start_date,
        end_date=update.end_date if update.end_date is not None else base_plan.end_date,
        campaign_duration_days=(
            update.campaign_duration_days
            if update.campaign_duration_days is not None
            else (
                None
                if (update.start_date is not None or update.end_date is not None)
                else base_plan.campaign_duration_days
            )
        ),
        measurement_period_start=scope.period_start,
        measurement_period_end=scope.period_end,
        industry=update.industry if update.industry is not None else scope.industry,
        ad_objective_label=(
            update.ad_objective_label
            if update.ad_objective_label is not None
            else scope.ad_objective
        ),
        budget_mode=budget_mode,
        target_metric=update.target_metric or base_plan.target_metric,
        target_results=target_results,
        total_budget=total_budget,
        daily_budget=daily_budget,
        budget_input_type=("daily" if daily_budget is not None else "total"),
        formula_version=base_plan.formula_version if base_plan.formula_version in {"campaign-planner-v1.0", "campaign-planner-v2.0"} else "campaign-planner-v2.0",  # type: ignore[arg-type]
        source_provider=base_plan.budget_plan.measurement_context.source_provider,
        manual_assumptions=manual_assumptions,
        assumption_strategy=(
            update.assumption_strategy
            or raw_prev.get("assumption_strategy", "fallback")
        ),
        ad_group_allocations=allocations,
        product_input=update.product_input or base_plan.product_input,
        editable_copy=update.editable_copy or base_plan.editable_copy,
    )

    ref_analytics = (
        base_plan.budget_plan.analytics
        if base_plan.budget_plan.has_verified_evidence
        and not base_plan.source_redaction_applied
        else None
    )
    ref_evidence = (
        tuple(
            SourceMetric.model_validate(
                item.model_dump(exclude={"status", "reason_codes"})
            )
            for item in base_plan.budget_plan.analytics.source_metrics
            if item.status == "AVAILABLE"
        )
        if ref_analytics is not None
        else ()
    )
    extracted = (
        ExtractedCampaignContext(
            origin=base_plan.source_origin,
            source_refs=base_plan.source_refs,
            creative_references=base_plan.creative_references,
            reference_ad_copy=base_plan.reference_ad_copy,
            evidence_references=tuple(
                ev
                for ev in base_plan.evidence_references
                if ev.reference_type not in {"benchmark", "user_input"}
            ),
            suggested_country_code=base_plan.country_code,
            suggested_creative_format=base_plan.creative_format,
            product_profile=base_plan.product_profile,
            reference_analytics=ref_analytics,
            reference_evidence=ref_evidence,
            retention_expires_at=base_plan.source_refs.earliest_retention_expires_at,
        )
        if base_plan.source_origin != "manual_product" or base_plan.source_redaction_applied
        else None
    )
    rebuilt = builder._assemble_plan(
        plan_input=merged_input, extracted=extracted, now=now
    )
    if base_plan.source_redaction_applied:
        rebuilt = rebuilt.model_copy(
            update={
                "source_redaction_applied": True,
                "source_redaction_reasons": base_plan.source_redaction_reasons,
            }
        )
    return rebuilt


def _record_to_draft(
    record: CampaignDraftRecord, plan: CampaignPlan
) -> CampaignDraft:
    return CampaignDraft(
        draft_id=record.draft_id,
        tenant_id=record.tenant_id,
        owner_user_id=record.owner_user_id,
        version=record.version,
        status=record.status,
        plan=plan,
        copied_from_draft_id=record.copied_from_draft_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )
