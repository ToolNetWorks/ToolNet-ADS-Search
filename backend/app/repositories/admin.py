"""PostgreSQL repositories for Admin Benchmarks, Policies, Audit Logs & Operations (TASK 18)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.admin import (
    AdminAuditLogRow,
    AdminPolicyConfigRow,
    BenchmarkRecordRow,
    DiscoveryTelemetryDailyRow,
)
from backend.app.models.advertisement import Advertisement
from backend.app.models.creative import Creative
from backend.app.models.estimation import (
    AdvertisementAnalytics,
    AdvertisementMetricEstimate,
)
from backend.app.models.fanpage import Fanpage
from backend.app.models.ingestion import CollectorJob
from backend.app.models.subscription import (
    PaymentTransactionRow,
    PaymentWebhookEventRow,
    SubscriptionPlanRow,
    TenantSubscriptionRow,
    UsageDailyCounterRow,
    UsageLedgerEntryRow,
)
from backend.app.models.user import Tenant, User, UserSession
from backend.app.repositories.base import affected_row_count


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AdminBenchmarkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_benchmarks(
        self,
        *,
        include_revoked: bool = True,
        geographic_scope: str | None = None,
        industry: str | None = None,
        ad_objective: str | None = None,
        kind: str | None = None,
        platform: str | None = None,
        limit: int = 200,
    ) -> list[BenchmarkRecordRow]:
        stmt = select(BenchmarkRecordRow)
        if not include_revoked:
            stmt = stmt.where(BenchmarkRecordRow.is_revoked.is_(False))
        if geographic_scope:
            stmt = stmt.where(BenchmarkRecordRow.geographic_scope == geographic_scope)
        if industry:
            stmt = stmt.where(BenchmarkRecordRow.industry == industry)
        if ad_objective:
            stmt = stmt.where(BenchmarkRecordRow.ad_objective == ad_objective)
        if kind:
            stmt = stmt.where(BenchmarkRecordRow.kind == kind)
        if platform:
            stmt = stmt.where(BenchmarkRecordRow.platform == platform)
        rows = await self.session.scalars(
            stmt.order_by(
                BenchmarkRecordRow.kind.asc(),
                BenchmarkRecordRow.geographic_scope.asc(),
                BenchmarkRecordRow.created_at.desc(),
            ).limit(limit)
        )
        return list(rows.all())

    async def get_by_id(self, benchmark_id: UUID) -> BenchmarkRecordRow | None:
        return await self.session.scalar(
            select(BenchmarkRecordRow).where(BenchmarkRecordRow.id == benchmark_id)
        )

    async def create_benchmark(self, values: Mapping[str, Any]) -> BenchmarkRecordRow:
        row = BenchmarkRecordRow(id=uuid4(), **dict(values))
        self.session.add(row)
        await self.session.flush()
        return row

    async def update_benchmark(
        self, benchmark_id: UUID, values: Mapping[str, Any]
    ) -> BenchmarkRecordRow | None:
        if values:
            await self.session.execute(
                update(BenchmarkRecordRow)
                .where(BenchmarkRecordRow.id == benchmark_id)
                .values(**dict(values), updated_at=_utc_now())
            )
        return await self.get_by_id(benchmark_id)

    async def revoke_benchmark(
        self, benchmark_id: UUID, *, reason: str, revoked_at: datetime, actor_user_id: UUID
    ) -> BenchmarkRecordRow | None:
        await self.session.execute(
            update(BenchmarkRecordRow)
            .where(BenchmarkRecordRow.id == benchmark_id)
            .values(
                is_revoked=True,
                verified=False,
                revoked_at=revoked_at.astimezone(UTC),
                revoked_reason=reason[:500],
                updated_by_user_id=actor_user_id,
                updated_at=revoked_at.astimezone(UTC),
            )
        )
        return await self.get_by_id(benchmark_id)

    async def invalidate_dependent_results(self) -> tuple[int, int]:
        """Invalidate cached estimation & analytics payloads after benchmark mutation/revocation."""
        now = _utc_now()
        est_res = await self.session.execute(
            update(AdvertisementMetricEstimate)
            .where(AdvertisementMetricEstimate.is_valid.is_(True))
            .values(
                is_valid=False,
                invalidated_at=now,
                invalidation_reason="admin_benchmark_changed",
            )
        )
        ana_res = await self.session.execute(
            update(AdvertisementAnalytics)
            .where(AdvertisementAnalytics.is_valid.is_(True))
            .values(is_valid=False)
        )
        return affected_row_count(est_res), affected_row_count(ana_res)


class AdminPolicyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_policy(self, key: str = "default") -> AdminPolicyConfigRow | None:
        return await self.session.scalar(
            select(AdminPolicyConfigRow).where(AdminPolicyConfigRow.policy_key == key)
        )

    async def upsert_policy(
        self, *, key: str = "default", values: Mapping[str, Any]
    ) -> AdminPolicyConfigRow:
        existing = await self.get_policy(key)
        if existing is None:
            row = AdminPolicyConfigRow(id=uuid4(), policy_key=key, **dict(values))
            self.session.add(row)
            await self.session.flush()
            return row
        await self.session.execute(
            update(AdminPolicyConfigRow)
            .where(AdminPolicyConfigRow.policy_key == key)
            .values(**dict(values), updated_at=_utc_now())
        )
        updated = await self.get_policy(key)
        assert updated is not None
        return updated


class AdminAuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record_event(
        self,
        *,
        actor_user_id: UUID,
        actor_email: str,
        action: str,
        target_type: str,
        target_id: str,
        before_state: dict[str, Any] | None,
        after_state: dict[str, Any] | None,
        effective_at: datetime,
        created_at: datetime,
    ) -> AdminAuditLogRow:
        row = AdminAuditLogRow(
            id=uuid4(),
            actor_user_id=actor_user_id,
            actor_email=actor_email[:320],
            action=action[:64],
            target_type=target_type[:64],
            target_id=target_id[:128],
            before_state=before_state,
            after_state=after_state,
            effective_at=effective_at.astimezone(UTC),
            created_at=created_at.astimezone(UTC),
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_events(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> list[AdminAuditLogRow]:
        stmt = select(AdminAuditLogRow)
        if target_type:
            stmt = stmt.where(AdminAuditLogRow.target_type == target_type)
        if target_id:
            stmt = stmt.where(AdminAuditLogRow.target_id == target_id)
        rows = await self.session.scalars(
            stmt.order_by(AdminAuditLogRow.created_at.desc(), AdminAuditLogRow.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(rows.all())


class AdminOperationsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_users(
        self,
        *,
        email_query: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[tuple[User, Tenant, str | None]]:
        stmt = (
            select(User, Tenant, SubscriptionPlanRow.plan_code)
            .join(Tenant, Tenant.id == User.tenant_id)
            .outerjoin(
                TenantSubscriptionRow,
                (TenantSubscriptionRow.tenant_id == Tenant.id)
                & (TenantSubscriptionRow.status == "active"),
            )
            .outerjoin(SubscriptionPlanRow, SubscriptionPlanRow.id == TenantSubscriptionRow.plan_id)
        )
        if email_query and email_query.strip():
            needle = f"%{email_query.strip().casefold()}%"
            stmt = stmt.where(User.email.ilike(needle))
        if status and status.strip():
            stmt = stmt.where(User.status == status.strip().casefold())
        rows = (await self.session.execute(stmt.order_by(User.created_at.desc()).limit(limit))).all()
        return [(row[0], row[1], row[2]) for row in rows]

    async def get_user_by_id(self, user_id: UUID) -> User | None:
        return await self.session.scalar(select(User).where(User.id == user_id))

    async def update_user_status(self, user_id: UUID, *, status: str, now: datetime) -> bool:
        res = await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(status=status, updated_at=now.astimezone(UTC))
        )
        if status == "suspended":
            await self.session.execute(
                update(UserSession)
                .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
                .values(revoked_at=now.astimezone(UTC))
            )
        return affected_row_count(res) > 0

    async def list_payments(
        self, *, limit: int = 100
    ) -> list[tuple[PaymentTransactionRow, str, str]]:
        rows = (
            await self.session.execute(
                select(PaymentTransactionRow, SubscriptionPlanRow.plan_code, Tenant.name)
                .join(SubscriptionPlanRow, SubscriptionPlanRow.id == PaymentTransactionRow.plan_id)
                .join(Tenant, Tenant.id == PaymentTransactionRow.tenant_id)
                .order_by(PaymentTransactionRow.created_at.desc())
                .limit(limit)
            )
        ).all()
        return [(r[0], str(r[1]), str(r[2])) for r in rows]

    async def list_webhook_events(self, *, limit: int = 100) -> list[PaymentWebhookEventRow]:
        rows = await self.session.scalars(
            select(PaymentWebhookEventRow)
            .order_by(PaymentWebhookEventRow.received_at.desc())
            .limit(limit)
        )
        return list(rows.all())

    async def list_collector_jobs(self, *, limit: int = 100) -> list[CollectorJob]:
        rows = await self.session.scalars(
            select(CollectorJob).order_by(CollectorJob.started_at.desc()).limit(limit)
        )
        return list(rows.all())

    async def summarize_usage_and_costs(self, *, day_utc: date) -> dict[str, Any]:
        total_users = int((await self.session.scalar(select(func.count()).select_from(User))) or 0)
        total_tenants = int((await self.session.scalar(select(func.count()).select_from(Tenant))) or 0)
        active_subs = int(
            (
                await self.session.scalar(
                    select(func.count())
                    .select_from(TenantSubscriptionRow)
                    .where(TenantSubscriptionRow.status == "active")
                )
            )
            or 0
        )
        paid_rev = await self.session.scalar(
            select(func.coalesce(func.sum(PaymentTransactionRow.amount_paid), 0)).where(
                PaymentTransactionRow.status == "paid"
            )
        )

        # Customer metered operations vs real upstream / AI requests recorded separately
        customer_ops: dict[str, int] = {}
        op_rows = (
            await self.session.execute(
                select(
                    UsageDailyCounterRow.operation_kind,
                    func.coalesce(func.sum(UsageDailyCounterRow.used_count), 0),
                )
                .where(UsageDailyCounterRow.usage_day_utc == day_utc)
                .group_by(UsageDailyCounterRow.operation_kind)
            )
        ).all()
        for kind, total in op_rows:
            customer_ops[str(kind)] = int(total or 0)

        provider_totals = (
            await self.session.execute(
                select(
                    func.coalesce(func.sum(UsageLedgerEntryRow.upstream_requests_made), 0),
                    func.coalesce(func.sum(UsageLedgerEntryRow.ai_requests_made), 0),
                ).where(UsageLedgerEntryRow.usage_day_utc == day_utc)
            )
        ).one()

        gateway_total_ledger = int(
            (
                await self.session.scalar(
                    select(
                        func.coalesce(
                            func.sum(UsageLedgerEntryRow.upstream_requests_made), 0
                        )
                    )
                )
            )
            or 0
        )

        day_start = datetime(day_utc.year, day_utc.month, day_utc.day, tzinfo=UTC)
        day_end = day_start + timedelta(days=1)
        has_image_expr = exists().where(
            Creative.advertisement_id == Advertisement.id,
            Creative.media_type == "image",
            Creative.media_url.is_not(None),
        )
        has_video_expr = exists().where(
            Creative.advertisement_id == Advertisement.id,
            Creative.media_type == "video",
            Creative.media_url.is_not(None),
        )
        ad_counts = (
            await self.session.execute(
                select(
                    func.count(Advertisement.id).label("total_unique_ads"),
                    func.count(Advertisement.id)
                    .filter(
                        and_(
                            Advertisement.first_seen_at >= day_start,
                            Advertisement.first_seen_at < day_end,
                        )
                    )
                    .label("new_ads_today"),
                    func.count(Advertisement.id)
                    .filter(Advertisement.status == "active")
                    .label("active_ads_count"),
                    func.count(Advertisement.id)
                    .filter(has_image_expr)
                    .label("ads_with_image_count"),
                    func.count(Advertisement.id)
                    .filter(has_video_expr)
                    .label("ads_with_video_count"),
                )
            )
        ).one()

        total_fanpages_collected = int(
            (await self.session.scalar(select(func.count()).select_from(Fanpage))) or 0
        )

        telemetry_row = (
            await self.session.execute(
                select(
                    func.coalesce(
                        func.sum(DiscoveryTelemetryDailyRow.discovery_feed_serves), 0
                    ).label("feed_total"),
                    func.coalesce(
                        func.sum(DiscoveryTelemetryDailyRow.discovery_feed_serves).filter(
                            DiscoveryTelemetryDailyRow.telemetry_day_utc == day_utc
                        ),
                        0,
                    ).label("feed_today"),
                    func.coalesce(
                        func.sum(DiscoveryTelemetryDailyRow.local_search_served), 0
                    ).label("local_total"),
                    func.coalesce(
                        func.sum(DiscoveryTelemetryDailyRow.local_search_served).filter(
                            DiscoveryTelemetryDailyRow.telemetry_day_utc == day_utc
                        ),
                        0,
                    ).label("local_today"),
                    func.coalesce(
                        func.sum(DiscoveryTelemetryDailyRow.gateway_search_served), 0
                    ).label("gateway_tel_total"),
                )
            )
        ).one()

        upstream_today = int(provider_totals[0] or 0)
        return {
            "total_users": total_users,
            "total_tenants": total_tenants,
            "active_subscriptions": active_subs,
            "paid_revenue_total": Decimal(str(paid_rev or 0)),
            "customer_operations_today": customer_ops,
            "upstream_requests_today": upstream_today,
            "ai_requests_today": int(provider_totals[1] or 0),
            "shared_warehouse": {
                "total_unique_ads": int(ad_counts.total_unique_ads or 0),
                "total_fanpages_collected": total_fanpages_collected,
                "new_ads_today": int(ad_counts.new_ads_today or 0),
                "active_ads_count": int(ad_counts.active_ads_count or 0),
                "ads_with_image_count": int(ad_counts.ads_with_image_count or 0),
                "ads_with_video_count": int(ad_counts.ads_with_video_count or 0),
                "discovery_feed_serves_today": int(telemetry_row.feed_today or 0),
                "discovery_feed_serves_total": int(telemetry_row.feed_total or 0),
                "local_cache_requests_today": int(telemetry_row.local_today or 0),
                "local_cache_requests_total": int(telemetry_row.local_total or 0),
                "gateway_requests_today": upstream_today,
                "gateway_requests_total": max(
                    gateway_total_ledger, int(telemetry_row.gateway_tel_total or 0)
                ),
            },
        }
