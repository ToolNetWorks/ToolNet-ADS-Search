"""Admin Dashboard orchestration service with role checks, invalidation & audit trail (TASK 18)."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.db.session import session_transaction
from backend.app.models.admin import AdminPolicyConfigRow, BenchmarkRecordRow
from backend.app.repositories.admin import (
    AdminAuditRepository,
    AdminBenchmarkRepository,
    AdminOperationsRepository,
    AdminPolicyRepository,
)
from backend.app.repositories.subscriptions import PostgresMediaDownloadLedger
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.admin.benchmark_meta import (
    encode_benchmark_metadata,
    parse_benchmark_metadata,
)
from backend.app.services.admin.exceptions import (
    AdminBenchmarkNotFoundError,
    AdminBenchmarkValidationError,
    AdminUserNotFoundError,
)
from backend.app.services.admin.schemas import (
    AdminAssignPlanRequest,
    AdminAuditLogEntry,
    AdminCollectorJobSummary,
    AdminOverviewStats,
    AdminPaymentSummary,
    AdminPolicyConfigRequest,
    AdminPolicyConfigSummary,
    AdminUserStatusUpdate,
    AdminUserSummary,
    AdminWebhookSummary,
    BenchmarkCreateRequest,
    BenchmarkMutationResponse,
    BenchmarkRevokeRequest,
    BenchmarkSummary,
    BenchmarkUpdateRequest,
    SharedWarehouseStats,
)
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.schemas import (
    BenchmarkConfidenceLevel,
    BenchmarkDataSourceType,
    MetricBenchmark,
)
from backend.app.services.auth.exceptions import InsufficientRoleError
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.collector.retention import (
    RetentionCleanupRequest,
    RetentionReport,
    RetentionService,
)
from backend.app.services.subscriptions import (
    SubscriptionPlanCreate,
    SubscriptionPlanSummary,
    SubscriptionPlanUpdate,
    SubscriptionService,
    TenantSubscriptionSummary,
)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _require_admin(actor: AuthenticatedActor) -> None:
    if actor.role != "admin":
        raise InsufficientRoleError()


def _parse_optional_date(raw: Any) -> date | None:
    if isinstance(raw, str) and raw:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _scenario_triplet(
    *,
    kind: str,
    lower_bound: Decimal,
    upper_bound: Decimal,
    base_value: Decimal | None,
) -> tuple[Decimal, Decimal, Decimal]:
    effective_base = (
        base_value
        if base_value is not None
        else (lower_bound + upper_bound) / Decimal(2)
    )
    if kind in {"ctr", "conversation_rate", "daily_budget"}:
        return lower_bound, effective_base, upper_bound
    return upper_bound, effective_base, lower_bound


def _benchmark_to_summary(row: BenchmarkRecordRow) -> BenchmarkSummary:
    clean_methodology, meta = parse_benchmark_metadata(row.methodology)
    lower = Decimal(row.lower_bound)
    upper = Decimal(row.upper_bound)
    base = Decimal(row.base_value) if row.base_value is not None else None
    conservative, effective_base, optimistic = _scenario_triplet(
        kind=row.kind, lower_bound=lower, upper_bound=upper, base_value=base
    )
    data_source_raw = meta.get("data_source_type")
    data_source_type: BenchmarkDataSourceType = (
        cast(BenchmarkDataSourceType, data_source_raw)
        if data_source_raw in {"OBSERVED", "USER_PROVIDED", "ADMIN_CONFIGURED", "ESTIMATED", "UNAVAILABLE"}
        else "ADMIN_CONFIGURED"
    )
    conf_raw = meta.get("confidence_level")
    confidence_level: BenchmarkConfidenceLevel | None = (
        cast(BenchmarkConfidenceLevel, conf_raw)
        if conf_raw in {"high", "medium", "low", "unavailable"}
        else None
    )
    sample_raw = meta.get("sample_size")
    sample_size = int(sample_raw) if isinstance(sample_raw, int) and sample_raw >= 1 else None
    return BenchmarkSummary(
        benchmark_id=row.id,
        kind=cast(
            Literal[
                "daily_budget",
                "cpm",
                "frequency",
                "ctr",
                "conversation_rate",
                "cpc",
                "cost_per_conversation",
            ],
            row.kind,
        ),
        geographic_scope=row.geographic_scope,
        platform=row.platform,
        media_type=row.media_type,
        currency=row.currency,
        industry=row.industry,
        ad_objective=row.ad_objective,
        budget_basis=cast(Literal["per_ad_day", "shared_campaign_day"] | None, meta.get("budget_basis")),
        conversion_basis=cast(Literal["clicks", "reach"] | None, meta.get("conversion_basis")),
        publisher_platform=cast(str | None, meta.get("publisher_platform")),
        rate_unit=cast(Literal["fraction", "percent"], row.rate_unit),
        lower_bound=lower,
        upper_bound=upper,
        base_value=base,
        conservative_value=conservative,
        effective_base_value=effective_base,
        optimistic_value=optimistic,
        valid_from=row.valid_from,
        valid_until=row.valid_until,
        source_reference=row.source_reference,
        methodology=clean_methodology,
        benchmark_version=row.benchmark_version,
        configuration_version=row.configuration_version,
        verified=row.verified,
        is_revoked=row.is_revoked,
        revoked_at=row.revoked_at,
        revoked_reason=row.revoked_reason,
        data_source_type=data_source_type,
        sample_size=sample_size,
        confidence_level=confidence_level,
        observation_period_start=_parse_optional_date(meta.get("observation_period_start")),
        observation_period_end=_parse_optional_date(meta.get("observation_period_end")),
        formula_version=str(meta.get("formula_version") or "campaign-planner-v2.0"),
        updated_at=row.updated_at,
    )


def _policy_to_summary(row: AdminPolicyConfigRow) -> AdminPolicyConfigSummary:
    return AdminPolicyConfigSummary(
        policy_key=row.policy_key,
        freshness_threshold_seconds=row.freshness_threshold_seconds,
        collector_batch_size=row.collector_batch_size,
        collector_max_pages_per_job=row.collector_max_pages_per_job,
        collector_max_concurrent_jobs=row.collector_max_concurrent_jobs,
        history_retention_days=row.history_retention_days,
        retention_batch_size=row.retention_batch_size,
        allow_live_refresh_for_paid_tiers=row.allow_live_refresh_for_paid_tiers,
        discovery_feed_page_size=int(getattr(row, "discovery_feed_page_size", 20) or 20),
        discovery_prioritize_active=bool(getattr(row, "discovery_prioritize_active", True)),
        discovery_prioritize_media=bool(getattr(row, "discovery_prioritize_media", True)),
        discovery_prioritize_recent=bool(getattr(row, "discovery_prioritize_recent", True)),
        discovery_prioritize_scored=bool(getattr(row, "discovery_prioritize_scored", True)),
        discovery_diversity_enabled=bool(getattr(row, "discovery_diversity_enabled", True)),
        effective_from=row.effective_from,
        notes=row.notes,
        updated_at=row.updated_at,
    )


def _sanitized_snapshot(data: Any) -> dict[str, Any]:
    if hasattr(data, "model_dump"):
        raw = data.model_dump(mode="json")
        if isinstance(raw, dict):
            return raw
    return dict(data) if isinstance(data, dict) else {"value": str(data)}


async def load_active_benchmark_registry(
    session_factory: SessionFactory | None = None,
) -> BenchmarkRegistry:
    """Resolve currently active, non-revoked DB benchmarks into a TASK 11.1 registry."""
    factory = session_factory or session_transaction
    async with factory() as session:
        rows = await AdminBenchmarkRepository(session).list_benchmarks(include_revoked=False)
    items: list[MetricBenchmark] = []
    for r in rows:
        clean_methodology, meta = parse_benchmark_metadata(r.methodology)
        data_source_raw = meta.get("data_source_type")
        data_source_type: BenchmarkDataSourceType = (
            cast(BenchmarkDataSourceType, data_source_raw)
            if data_source_raw in {"OBSERVED", "USER_PROVIDED", "ADMIN_CONFIGURED", "ESTIMATED", "UNAVAILABLE"}
            else "ADMIN_CONFIGURED"
        )
        conf_raw = meta.get("confidence_level")
        confidence_level: BenchmarkConfidenceLevel | None = (
            cast(BenchmarkConfidenceLevel, conf_raw)
            if conf_raw in {"high", "medium", "low", "unavailable"}
            else None
        )
        sample_raw = meta.get("sample_size")
        sample_size = int(sample_raw) if isinstance(sample_raw, int) and sample_raw >= 1 else None
        items.append(
            MetricBenchmark(
                kind=cast(Any, r.kind),
                geographic_scope=r.geographic_scope,
                platform=r.platform,
                media_type=cast(Any, r.media_type),
                currency=r.currency,
                industry=r.industry,
                ad_objective=r.ad_objective,
                budget_basis=cast(Literal["per_ad_day", "shared_campaign_day"] | None, meta.get("budget_basis")),
                conversion_basis=cast(Literal["clicks", "reach"] | None, meta.get("conversion_basis")),
                publisher_platform=cast(str | None, meta.get("publisher_platform")),
                rate_unit=cast(Any, r.rate_unit),
                lower_bound=Decimal(r.lower_bound),
                upper_bound=Decimal(r.upper_bound),
                base_value=Decimal(r.base_value) if r.base_value is not None else None,
                valid_from=r.valid_from,
                valid_until=r.valid_until,
                source_reference=r.source_reference,
                methodology=clean_methodology,
                benchmark_version=r.benchmark_version,
                configuration_version=r.configuration_version,
                verified=r.verified,
                data_source_type=data_source_type,
                sample_size=sample_size,
                confidence_level=confidence_level,
                observation_period_start=_parse_optional_date(meta.get("observation_period_start")),
                observation_period_end=_parse_optional_date(meta.get("observation_period_end")),
                last_updated=r.updated_at,
                formula_version=cast(str | None, meta.get("formula_version")),
            )
        )
    return BenchmarkRegistry(items)


class AdminService:
    """Strict admin-only governance across plans, benchmarks, policies, users & audit."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        session_factory: SessionFactory | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._clock = clock or _utc_now
        self._subscriptions = SubscriptionService(
            settings=self.settings,
            session_factory=self._session_factory,
            clock=self._clock,
        )
        self._media_ledger = PostgresMediaDownloadLedger(session_factory=self._session_factory)

    async def get_overview(self, actor: AuthenticatedActor) -> AdminOverviewStats:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            summary = await AdminOperationsRepository(session).summarize_usage_and_costs(
                day_utc=now.date()
            )
        media_stats = await self._media_ledger.get_usage_stats()
        wh_raw = summary.get("shared_warehouse") or {}
        shared_warehouse = SharedWarehouseStats(**wh_raw)
        return AdminOverviewStats(
            generated_at=now,
            total_users=summary["total_users"],
            total_tenants=summary["total_tenants"],
            active_subscriptions=summary["active_subscriptions"],
            paid_revenue_total=summary["paid_revenue_total"],
            customer_operations_today=summary["customer_operations_today"],
            upstream_requests_today=summary["upstream_requests_today"],
            ai_requests_today=summary["ai_requests_today"],
            media_download_stats=media_stats,
            shared_warehouse=shared_warehouse,
        )

    async def list_users(
        self,
        actor: AuthenticatedActor,
        *,
        email_query: str | None = None,
        status: str | None = None,
    ) -> tuple[AdminUserSummary, ...]:
        _require_admin(actor)
        async with self._session_factory() as session:
            rows = await AdminOperationsRepository(session).list_users(
                email_query=email_query, status=status
            )
        return tuple(
            AdminUserSummary(
                user_id=u.id,
                tenant_id=t.id,
                tenant_name=t.name,
                email=u.email,
                full_name=u.full_name,
                role=cast(Literal["customer", "admin"], u.role),
                status=u.status,
                active_plan_code=plan_code,
                last_login_at=u.last_login_at,
                created_at=u.created_at,
            )
            for u, t, plan_code in rows
        )

    async def update_user_status(
        self, actor: AuthenticatedActor, user_id: UUID, payload: AdminUserStatusUpdate
    ) -> AdminUserSummary:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            ops = AdminOperationsRepository(session)
            target = await ops.get_user_by_id(user_id)
            if target is None:
                raise AdminUserNotFoundError()
            before = {"status": target.status, "email": target.email}
            await ops.update_user_status(user_id, status=payload.status, now=now)
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="user_status_updated",
                target_type="user",
                target_id=str(user_id),
                before_state=before,
                after_state={"status": payload.status, "reason": payload.reason},
                effective_at=now,
                created_at=now,
            )
            users = await ops.list_users(email_query=target.email, limit=5)
            matched = next((item for item in users if item[0].id == user_id), None)
            assert matched is not None
            u, t, plan_code = matched
            return AdminUserSummary(
                user_id=u.id,
                tenant_id=t.id,
                tenant_name=t.name,
                email=u.email,
                full_name=u.full_name,
                role=cast(Literal["customer", "admin"], u.role),
                status=u.status,
                active_plan_code=plan_code,
                last_login_at=u.last_login_at,
                created_at=u.created_at,
            )

    async def list_all_plans(
        self, actor: AuthenticatedActor
    ) -> tuple[SubscriptionPlanSummary, ...]:
        _require_admin(actor)
        return await self._subscriptions.list_plans(include_inactive=True, include_private=True)

    async def create_plan(
        self, actor: AuthenticatedActor, data: SubscriptionPlanCreate
    ) -> SubscriptionPlanSummary:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        created = await self._subscriptions.create_plan(data)
        async with self._session_factory() as session:
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="plan_created",
                target_type="subscription_plan",
                target_id=created.plan_code,
                before_state=None,
                after_state=_sanitized_snapshot(created),
                effective_at=created.effective_from or now,
                created_at=now,
            )
        return created

    async def update_plan(
        self, actor: AuthenticatedActor, plan_code: str, data: SubscriptionPlanUpdate
    ) -> SubscriptionPlanSummary:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        before_list = await self._subscriptions.list_plans(
            include_inactive=True, include_private=True
        )
        before_plan = next((p for p in before_list if p.plan_code == plan_code.casefold()), None)
        updated = await self._subscriptions.update_plan(plan_code, data)
        async with self._session_factory() as session:
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="plan_updated",
                target_type="subscription_plan",
                target_id=updated.plan_code,
                before_state=_sanitized_snapshot(before_plan) if before_plan else None,
                after_state=_sanitized_snapshot(updated),
                effective_at=updated.effective_from or now,
                created_at=now,
            )
        return updated

    async def assign_tenant_plan(
        self, actor: AuthenticatedActor, payload: AdminAssignPlanRequest
    ) -> TenantSubscriptionSummary:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        before_sub = await self._subscriptions.get_tenant_subscription(payload.tenant_id)
        sub = await self._subscriptions.assign_plan(
            tenant_id=payload.tenant_id,
            plan_code=payload.plan_code,
            duration_days=payload.duration_days,
            source_reference=f"admin:{actor.user_id}",
        )
        async with self._session_factory() as session:
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="tenant_plan_assigned",
                target_type="tenant",
                target_id=str(payload.tenant_id),
                before_state={"plan_code": before_sub.plan.plan_code} if before_sub else None,
                after_state={"plan_code": sub.plan.plan_code, "reason": payload.reason},
                effective_at=now,
                created_at=now,
            )
        return sub

    async def list_benchmarks(
        self,
        actor: AuthenticatedActor,
        *,
        include_revoked: bool = True,
        geographic_scope: str | None = None,
        industry: str | None = None,
        ad_objective: str | None = None,
        kind: str | None = None,
        platform: str | None = None,
    ) -> tuple[BenchmarkSummary, ...]:
        _require_admin(actor)
        async with self._session_factory() as session:
            rows = await AdminBenchmarkRepository(session).list_benchmarks(
                include_revoked=include_revoked,
                geographic_scope=geographic_scope,
                industry=industry,
                ad_objective=ad_objective,
                kind=kind,
                platform=platform,
            )
        return tuple(_benchmark_to_summary(r) for r in rows)

    async def create_benchmark(
        self, actor: AuthenticatedActor, payload: BenchmarkCreateRequest
    ) -> BenchmarkMutationResponse:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        encoded_methodology = encode_benchmark_metadata(
            payload.methodology,
            budget_basis=payload.budget_basis,
            conversion_basis=payload.conversion_basis,
            publisher_platform=payload.publisher_platform,
            data_source_type=payload.data_source_type,
            sample_size=payload.sample_size,
            confidence_level=payload.confidence_level,
            observation_period_start=payload.observation_period_start,
            observation_period_end=payload.observation_period_end,
            formula_version=payload.formula_version,
        )
        db_values = payload.model_dump(
            exclude={
                "conservative_value",
                "optimistic_value",
                "budget_basis",
                "conversion_basis",
                "publisher_platform",
                "data_source_type",
                "sample_size",
                "confidence_level",
                "observation_period_start",
                "observation_period_end",
                "formula_version",
            }
        )
        db_values["methodology"] = encoded_methodology
        db_values["updated_by_user_id"] = actor.user_id
        async with self._session_factory() as session:
            repo = AdminBenchmarkRepository(session)
            row = await repo.create_benchmark(db_values)
            est_inv, ana_inv = await repo.invalidate_dependent_results()
            summary = _benchmark_to_summary(row)
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="benchmark_created",
                target_type="benchmark",
                target_id=str(row.id),
                before_state=None,
                after_state=_sanitized_snapshot(summary),
                effective_at=payload.valid_from,
                created_at=now,
            )
            return BenchmarkMutationResponse(
                benchmark=summary,
                estimates_invalidated=est_inv,
                analytics_invalidated=ana_inv,
            )

    async def update_benchmark(
        self, actor: AuthenticatedActor, benchmark_id: UUID, payload: BenchmarkUpdateRequest
    ) -> BenchmarkMutationResponse:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        updates = payload.model_dump(exclude_unset=True)
        async with self._session_factory() as session:
            repo = AdminBenchmarkRepository(session)
            existing = await repo.get_by_id(benchmark_id)
            if existing is None:
                raise AdminBenchmarkNotFoundError()
            before = _benchmark_to_summary(existing)

            # Handle V2 scenario updates cleanly when conservative/optimistic values are submitted
            cons_in = updates.pop("conservative_value", None)
            opt_in = updates.pop("optimistic_value", None)
            if cons_in is not None or opt_in is not None:
                cons_val = Decimal(cons_in) if cons_in is not None else before.conservative_value
                opt_val = Decimal(opt_in) if opt_in is not None else before.optimistic_value
                assert cons_val is not None and opt_val is not None
                if existing.kind in {"ctr", "conversation_rate", "daily_budget"}:
                    updates.setdefault("lower_bound", cons_val)
                    updates.setdefault("upper_bound", opt_val)
                else:
                    updates.setdefault("lower_bound", opt_val)
                    updates.setdefault("upper_bound", cons_val)

            meta_updates: dict[str, Any] = {}
            for meta_key in (
                "budget_basis",
                "conversion_basis",
                "publisher_platform",
                "data_source_type",
                "sample_size",
                "confidence_level",
                "observation_period_start",
                "observation_period_end",
                "formula_version",
            ):
                if meta_key in updates:
                    meta_updates[meta_key] = updates.pop(meta_key)

            clean_meth_base = updates.pop("methodology", before.methodology)
            if meta_updates or clean_meth_base != before.methodology or any(
                getattr(before, mk) is not None
                for mk in ("budget_basis", "conversion_basis", "publisher_platform", "sample_size", "confidence_level", "observation_period_start")
            ) or before.data_source_type != "ADMIN_CONFIGURED" or before.formula_version != "campaign-planner-v2.0":
                updates["methodology"] = encode_benchmark_metadata(
                    clean_meth_base,
                    budget_basis=meta_updates.get("budget_basis", before.budget_basis),
                    conversion_basis=meta_updates.get("conversion_basis", before.conversion_basis),
                    publisher_platform=meta_updates.get("publisher_platform", before.publisher_platform),
                    data_source_type=meta_updates.get("data_source_type", before.data_source_type),
                    sample_size=meta_updates.get("sample_size", before.sample_size),
                    confidence_level=meta_updates.get("confidence_level", before.confidence_level),
                    observation_period_start=meta_updates.get("observation_period_start", before.observation_period_start),
                    observation_period_end=meta_updates.get("observation_period_end", before.observation_period_end),
                    formula_version=meta_updates.get("formula_version", before.formula_version),
                )

            merged_pub = meta_updates.get("publisher_platform", before.publisher_platform) or None
            merged_ds = meta_updates.get("data_source_type", before.data_source_type)
            merged_sample = meta_updates.get("sample_size", before.sample_size)
            merged_conf = meta_updates.get("confidence_level", before.confidence_level)
            merged_obs_s = meta_updates.get("observation_period_start", before.observation_period_start)
            merged_obs_e = meta_updates.get("observation_period_end", before.observation_period_end)
            merged_fv = meta_updates.get("formula_version", before.formula_version)

            candidate_dict = {
                "kind": existing.kind,
                "geographic_scope": updates.get("geographic_scope", existing.geographic_scope),
                "platform": updates.get("platform", existing.platform),
                "media_type": updates.get("media_type", existing.media_type),
                "currency": updates.get("currency", existing.currency),
                "industry": updates.get("industry", existing.industry) or None,
                "ad_objective": updates.get("ad_objective", existing.ad_objective) or None,
                "budget_basis": meta_updates.get("budget_basis", before.budget_basis),
                "conversion_basis": meta_updates.get("conversion_basis", before.conversion_basis),
                "publisher_platform": merged_pub,
                "rate_unit": updates.get("rate_unit", existing.rate_unit),
                "lower_bound": updates.get("lower_bound", Decimal(existing.lower_bound)),
                "upper_bound": updates.get("upper_bound", Decimal(existing.upper_bound)),
                "base_value": updates.get(
                    "base_value",
                    Decimal(existing.base_value) if existing.base_value is not None else None,
                ),
                "valid_from": updates.get("valid_from", existing.valid_from),
                "valid_until": updates.get("valid_until", existing.valid_until),
                "source_reference": updates.get("source_reference", existing.source_reference),
                "methodology": clean_meth_base,
                "benchmark_version": updates.get("benchmark_version", existing.benchmark_version),
                "configuration_version": updates.get(
                    "configuration_version", existing.configuration_version
                ),
                "verified": updates.get("verified", existing.verified),
                "data_source_type": merged_ds,
                "sample_size": merged_sample,
                "confidence_level": merged_conf,
                "observation_period_start": merged_obs_s,
                "observation_period_end": merged_obs_e,
                "formula_version": merged_fv,
            }
            try:
                BenchmarkCreateRequest.model_validate(candidate_dict)
            except Exception as exc:
                raise AdminBenchmarkValidationError() from exc

            for nullable_col in ("industry", "ad_objective"):
                if nullable_col in updates and updates[nullable_col] == "":
                    updates[nullable_col] = None
            updates["updated_by_user_id"] = actor.user_id
            updated_row = await repo.update_benchmark(benchmark_id, updates)
            assert updated_row is not None
            est_inv, ana_inv = await repo.invalidate_dependent_results()
            after = _benchmark_to_summary(updated_row)
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="benchmark_updated",
                target_type="benchmark",
                target_id=str(benchmark_id),
                before_state=_sanitized_snapshot(before),
                after_state=_sanitized_snapshot(after),
                effective_at=after.valid_from,
                created_at=now,
            )
            return BenchmarkMutationResponse(
                benchmark=after,
                estimates_invalidated=est_inv,
                analytics_invalidated=ana_inv,
            )

    async def revoke_benchmark(
        self, actor: AuthenticatedActor, benchmark_id: UUID, payload: BenchmarkRevokeRequest
    ) -> BenchmarkMutationResponse:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            repo = AdminBenchmarkRepository(session)
            existing = await repo.get_by_id(benchmark_id)
            if existing is None:
                raise AdminBenchmarkNotFoundError()
            before = _benchmark_to_summary(existing)
            revoked = await repo.revoke_benchmark(
                benchmark_id, reason=payload.reason, revoked_at=now, actor_user_id=actor.user_id
            )
            assert revoked is not None
            est_inv, ana_inv = await repo.invalidate_dependent_results()
            after = _benchmark_to_summary(revoked)
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="benchmark_revoked",
                target_type="benchmark",
                target_id=str(benchmark_id),
                before_state=_sanitized_snapshot(before),
                after_state=_sanitized_snapshot(after),
                effective_at=now,
                created_at=now,
            )
            return BenchmarkMutationResponse(
                benchmark=after,
                estimates_invalidated=est_inv,
                analytics_invalidated=ana_inv,
            )

    async def get_policy_config(self, actor: AuthenticatedActor) -> AdminPolicyConfigSummary:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            row = await AdminPolicyRepository(session).get_policy("default")
        if row is not None:
            return _policy_to_summary(row)
        return AdminPolicyConfigSummary(
            policy_key="default",
            freshness_threshold_seconds=self.settings.local_search_freshness_seconds,
            collector_batch_size=self.settings.collector_batch_size,
            collector_max_pages_per_job=self.settings.collector_max_pages_per_job,
            collector_max_concurrent_jobs=self.settings.collector_max_concurrent_jobs,
            history_retention_days=90,
            retention_batch_size=self.settings.ads_retention_batch_size,
            allow_live_refresh_for_paid_tiers=False,
            discovery_feed_page_size=20,
            discovery_prioritize_active=True,
            discovery_prioritize_media=True,
            discovery_prioritize_recent=True,
            discovery_prioritize_scored=True,
            discovery_diversity_enabled=True,
            effective_from=now,
            notes="Derived from active application defaults (not yet customized in DB).",
            updated_at=now,
        )

    async def update_policy_config(
        self, actor: AuthenticatedActor, payload: AdminPolicyConfigRequest
    ) -> AdminPolicyConfigSummary:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        before = await self.get_policy_config(actor)
        effective_from = payload.effective_from or now
        async with self._session_factory() as session:
            row = await AdminPolicyRepository(session).upsert_policy(
                key="default",
                values={
                    **payload.model_dump(exclude={"effective_from"}),
                    "effective_from": effective_from,
                    "updated_by_user_id": actor.user_id,
                },
            )
            after = _policy_to_summary(row)
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="policy_updated",
                target_type="admin_policy",
                target_id="default",
                before_state=_sanitized_snapshot(before),
                after_state=_sanitized_snapshot(after),
                effective_at=effective_from,
                created_at=now,
            )
            return after

    async def list_payments(
        self, actor: AuthenticatedActor
    ) -> tuple[AdminPaymentSummary, ...]:
        _require_admin(actor)
        async with self._session_factory() as session:
            rows = await AdminOperationsRepository(session).list_payments()
        return tuple(
            AdminPaymentSummary(
                transaction_id=tx.id,
                order_code=tx.order_code,
                tenant_id=tx.tenant_id,
                tenant_name=tenant_name,
                plan_code=plan_code,
                provider=tx.provider,
                amount_expected=Decimal(tx.amount_expected),
                amount_paid=Decimal(tx.amount_paid) if tx.amount_paid is not None else None,
                currency=tx.currency,
                status=tx.status,
                external_reference=tx.external_reference,
                paid_at=tx.paid_at,
                created_at=tx.created_at,
            )
            for tx, plan_code, tenant_name in rows
        )

    async def list_webhooks(
        self, actor: AuthenticatedActor
    ) -> tuple[AdminWebhookSummary, ...]:
        _require_admin(actor)
        async with self._session_factory() as session:
            rows = await AdminOperationsRepository(session).list_webhook_events()
        return tuple(
            AdminWebhookSummary(
                webhook_id=r.id,
                provider=r.provider,
                external_event_id=r.external_event_id,
                order_code=r.order_code,
                processing_status=r.processing_status,
                amount_received=(
                    Decimal(r.amount_received) if r.amount_received is not None else None
                ),
                error_reason=r.error_reason,
                received_at=r.received_at,
            )
            for r in rows
        )

    async def list_collector_jobs(
        self, actor: AuthenticatedActor
    ) -> tuple[AdminCollectorJobSummary, ...]:
        _require_admin(actor)
        async with self._session_factory() as session:
            rows = await AdminOperationsRepository(session).list_collector_jobs()
        return tuple(
            AdminCollectorJobSummary(
                job_id=j.id,
                provider=j.provider,
                operation=j.operation,
                status=j.status,
                records_received=j.records_received,
                records_inserted=j.records_inserted,
                records_updated=j.records_updated,
                records_skipped=j.records_skipped,
                error_code=j.error_code,
                started_at=j.started_at,
                completed_at=j.completed_at,
            )
            for j in rows
        )

    async def run_retention_cleanup(
        self, actor: AuthenticatedActor, *, dry_run: bool = True
    ) -> RetentionReport:
        _require_admin(actor)
        now = self._clock().astimezone(UTC)
        service = RetentionService(
            settings=self.settings,
            policy_registry=self.policy_registry,
            session_factory=self._session_factory,
            clock=self._clock,
        )
        report = await service.run_cleanup(RetentionCleanupRequest(dry_run=dry_run))
        async with self._session_factory() as session:
            await AdminAuditRepository(session).record_event(
                actor_user_id=actor.user_id,
                actor_email=actor.email,
                action="retention_run",
                target_type="retention",
                target_id="dry_run" if dry_run else "execute",
                before_state=None,
                after_state={
                    "dry_run": dry_run,
                    "ads_deleted": report.ads_deleted,
                    "analytics_invalidated": report.analytics_invalidated,
                },
                effective_at=now,
                created_at=now,
            )
        return report

    async def list_audit_logs(
        self,
        actor: AuthenticatedActor,
        *,
        limit: int = 100,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> tuple[AdminAuditLogEntry, ...]:
        _require_admin(actor)
        async with self._session_factory() as session:
            rows = await AdminAuditRepository(session).list_events(
                limit=limit, target_type=target_type, target_id=target_id
            )
        return tuple(
            AdminAuditLogEntry(
                audit_id=r.id,
                actor_user_id=r.actor_user_id,
                actor_email=r.actor_email,
                action=r.action,
                target_type=r.target_type,
                target_id=r.target_id,
                before_state=r.before_state,
                after_state=r.after_state,
                effective_at=r.effective_at,
                created_at=r.created_at,
            )
            for r in rows
        )
