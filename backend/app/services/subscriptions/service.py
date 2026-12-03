"""Configurable subscription management, entitlement resolution, and atomic quota metering (TASK 16)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.db.session import session_transaction, single_statement_read
from backend.app.models.subscription import SubscriptionPlanRow, TenantSubscriptionRow
from backend.app.models.user import Tenant, User
from backend.app.repositories.subscriptions import (
    SubscriptionRepository,
    UsageMeteringRepository,
)
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.campaign import CampaignEntitlementSpec
from backend.app.schemas.history_favorites import UserActivityEntitlementSpec
from backend.app.schemas.media_download import MediaDownloadEntitlementSpec
from backend.app.services.subscriptions.exceptions import (
    DuplicateIdempotencyKeyError,
    ImageRecognitionQuotaExceededError,
    SearchQuotaExceededError,
    SubscriptionExpiredError,
    SubscriptionPlanConflictError,
    SubscriptionPlanNotFoundError,
    UpstreamProviderQuotaExhaustedError,
    UpstreamRefreshQuotaExceededError,
    VideoRecognitionQuotaExceededError,
)
from backend.app.services.subscriptions.schemas import (
    OperationUsageSummary,
    QuotaConsumptionResult,
    ResolvedEntitlementSnapshot,
    SubscriptionPlanCreate,
    SubscriptionPlanSummary,
    SubscriptionPlanUpdate,
    SubscriptionStatus,
    TenantSubscriptionSummary,
    UsageOperationKind,
    WorkspaceUsageSummary,
)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]

_OPERATION_LIMIT_FIELD: dict[UsageOperationKind, str] = {
    "search": "daily_search_limit",
    "image_recognition": "daily_image_recognition_limit",
    "video_recognition": "daily_video_recognition_limit",
    "upstream_refresh": "daily_upstream_refresh_limit",
    "media_download": "daily_media_download_limit",
}

_OPERATION_ERROR_CLS: dict[UsageOperationKind, type[Exception]] = {
    "search": SearchQuotaExceededError,
    "image_recognition": ImageRecognitionQuotaExceededError,
    "video_recognition": VideoRecognitionQuotaExceededError,
    "upstream_refresh": UpstreamRefreshQuotaExceededError,
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _plan_row_to_summary(row: SubscriptionPlanRow) -> SubscriptionPlanSummary:
    return SubscriptionPlanSummary(
        plan_id=row.id,
        plan_code=row.plan_code,
        display_name=row.display_name,
        tier_order=row.tier_order,
        billing_cycle_days=row.billing_cycle_days,
        price_amount=Decimal(row.price_amount),
        currency=row.currency,
        is_active=row.is_active,
        is_public=row.is_public,
        cycle_search_limit=row.cycle_search_limit,
        daily_search_limit=row.daily_search_limit,
        daily_image_recognition_limit=row.daily_image_recognition_limit,
        daily_video_recognition_limit=row.daily_video_recognition_limit,
        daily_upstream_refresh_limit=row.daily_upstream_refresh_limit,
        daily_media_download_limit=row.daily_media_download_limit,
        can_use_advanced_filters=row.can_use_advanced_filters,
        can_use_competitor_analytics=row.can_use_competitor_analytics,
        can_use_campaign_builder=row.can_use_campaign_builder,
        can_export_campaign_plan=row.can_export_campaign_plan,
        can_use_search_history=row.can_use_search_history,
        can_rerun_history_queries=row.can_rerun_history_queries,
        can_save_favorites=row.can_save_favorites,
        can_manage_collections=row.can_manage_collections,
        can_download_video=row.can_download_video,
        can_download_image=row.can_download_image,
        can_download_thumbnail=row.can_download_thumbnail,
        can_refresh_expired_media_url=row.can_refresh_expired_media_url,
        history_retention_days=row.history_retention_days,
        max_history_entries=row.max_history_entries,
        max_saved_favorites=row.max_saved_favorites,
        max_collections=row.max_collections,
        max_saved_drafts=row.max_saved_drafts,
        max_media_declared_bytes=row.max_media_declared_bytes,
        max_concurrent_media_requests=row.max_concurrent_media_requests,
        fair_use_rpm=row.fair_use_rpm,
        effective_from=row.effective_from,
        notes=row.notes,
    )


def _plan_to_entitlements(
    plan: SubscriptionPlanSummary, *, status: SubscriptionStatus
) -> ResolvedEntitlementSnapshot:
    is_active = status == "active"
    return ResolvedEntitlementSnapshot(
        plan_code=plan.plan_code,
        subscription_status=status,
        can_use_advanced_filters=is_active and plan.can_use_advanced_filters,
        can_use_competitor_analytics=is_active and plan.can_use_competitor_analytics,
        cycle_search_limit=plan.cycle_search_limit if is_active else None,
        daily_search_limit=plan.daily_search_limit if is_active else 0,
        daily_image_recognition_limit=plan.daily_image_recognition_limit if is_active else 0,
        daily_video_recognition_limit=plan.daily_video_recognition_limit if is_active else 0,
        daily_upstream_refresh_limit=plan.daily_upstream_refresh_limit if is_active else 0,
        daily_media_download_limit=plan.daily_media_download_limit if is_active else 0,
        fair_use_rpm=plan.fair_use_rpm,
        history_favorites=UserActivityEntitlementSpec(
            plan_code=plan.plan_code,
            can_use_search_history=is_active and plan.can_use_search_history,
            can_rerun_history_queries=is_active and plan.can_rerun_history_queries,
            can_save_favorites=is_active and plan.can_save_favorites,
            can_manage_collections=is_active and plan.can_manage_collections,
            history_retention_days=plan.history_retention_days,
            max_history_entries=plan.max_history_entries,
            max_saved_favorites=plan.max_saved_favorites,
            max_collections=plan.max_collections,
        ),
        campaign=CampaignEntitlementSpec(
            plan_code=plan.plan_code,
            can_use_campaign_builder=is_active and plan.can_use_campaign_builder,
            can_export_campaign_plan=is_active and plan.can_export_campaign_plan,
            can_use_competitor_references=is_active and plan.can_use_competitor_analytics,
            max_saved_drafts=plan.max_saved_drafts,
        ),
        media_download=MediaDownloadEntitlementSpec(
            plan_code=plan.plan_code,
            can_download_image=is_active and plan.can_download_image,
            can_download_video=is_active and plan.can_download_video,
            can_download_thumbnail=is_active and plan.can_download_thumbnail,
            can_refresh_expired_media_url=is_active and plan.can_refresh_expired_media_url,
            daily_download_request_limit=plan.daily_media_download_limit if is_active else 0,
            max_declared_bytes=plan.max_media_declared_bytes,
            max_concurrent_requests=plan.max_concurrent_media_requests,
        ),
    )


def _fail_closed_entitlements() -> ResolvedEntitlementSnapshot:
    return ResolvedEntitlementSnapshot(
        plan_code="unsubscribed",
        subscription_status="expired",
        can_use_advanced_filters=False,
        can_use_competitor_analytics=False,
        daily_search_limit=0,
        daily_image_recognition_limit=0,
        daily_video_recognition_limit=0,
        daily_upstream_refresh_limit=0,
        daily_media_download_limit=0,
        fair_use_rpm=10,
        history_favorites=UserActivityEntitlementSpec(
            plan_code="unsubscribed",
            can_use_search_history=False,
            can_rerun_history_queries=False,
            can_save_favorites=False,
            can_manage_collections=False,
            max_history_entries=0,
            max_saved_favorites=0,
            max_collections=0,
        ),
        campaign=CampaignEntitlementSpec(
            plan_code="unsubscribed",
            can_use_campaign_builder=False,
            can_export_campaign_plan=False,
            can_use_competitor_references=False,
            max_saved_drafts=0,
        ),
        media_download=MediaDownloadEntitlementSpec(
            plan_code="unsubscribed",
            can_download_image=False,
            can_download_video=False,
            can_download_thumbnail=False,
            can_refresh_expired_media_url=False,
            daily_download_request_limit=0,
            max_concurrent_requests=1,
        ),
    )


def _search_period(subscription: TenantSubscriptionSummary, now: datetime) -> tuple[datetime, datetime]:
    if subscription.plan.cycle_search_limit is None:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start, start + timedelta(days=1)
    if subscription.starts_at is None:
        raise SubscriptionExpiredError()
    period = timedelta(days=subscription.plan.billing_cycle_days)
    start = subscription.starts_at + ((now - subscription.starts_at) // period) * period
    return start, start + period


class SubscriptionService:
    """Server-side configurable plans, tenant entitlement resolution, and usage accounting."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        session_factory: SessionFactory | None = None,
        request_scoped: bool = False,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._request_scoped = request_scoped
        self._read_session_factory = single_statement_read if request_scoped and session_factory in (None, session_transaction) else self._session_factory
        self._search_subscription: TenantSubscriptionSummary | None = None
        self._clock = clock or _utc_now

    async def list_plans(
        self, *, include_inactive: bool = False, include_private: bool = False
    ) -> tuple[SubscriptionPlanSummary, ...]:
        async with self._session_factory() as session:
            rows = await SubscriptionRepository(session).list_plans(
                include_inactive=include_inactive, include_private=include_private
            )
            return tuple(_plan_row_to_summary(r) for r in rows)

    async def create_plan(self, data: SubscriptionPlanCreate) -> SubscriptionPlanSummary:
        async with self._session_factory() as session:
            repo = SubscriptionRepository(session)
            try:
                row = await repo.create_plan(data.model_dump())
            except IntegrityError:
                raise SubscriptionPlanConflictError() from None
            return _plan_row_to_summary(row)

    async def update_plan(
        self, plan_code: str, data: SubscriptionPlanUpdate
    ) -> SubscriptionPlanSummary:
        values = data.model_dump(exclude_unset=True)
        async with self._session_factory() as session:
            row = await SubscriptionRepository(session).update_plan(plan_code, values)
            if row is None:
                raise SubscriptionPlanNotFoundError()
            return _plan_row_to_summary(row)

    async def seed_plans(self, plans: Sequence[SubscriptionPlanCreate]) -> int:
        """Idempotently register caller-provided tier specifications without hardcoding prices."""
        created = 0
        async with self._session_factory() as session:
            repo = SubscriptionRepository(session)
            for item in plans:
                existing = await repo.get_plan_by_code(item.plan_code)
                if existing is None:
                    await repo.create_plan(item.model_dump())
                    created += 1
        return created

    async def assign_plan(
        self,
        *,
        tenant_id: UUID,
        plan_code: str,
        duration_days: int | None = None,
        source_reference: str | None = None,
    ) -> TenantSubscriptionSummary:
        now = self._clock().astimezone(UTC)
        async with self._session_factory() as session:
            repo = SubscriptionRepository(session)
            plan = await repo.get_plan_by_code(plan_code)
            if plan is None or not plan.is_active:
                raise SubscriptionPlanNotFoundError()
            await repo.expire_or_cancel_previous(
                tenant_id=tenant_id, new_status="canceled", now=now
            )
            days = duration_days if duration_days is not None else plan.billing_cycle_days
            expires_at = (
                None if plan.plan_code == "free" and duration_days is None else now + timedelta(days=days)
            )
            sub = await repo.create_subscription(
                tenant_id=tenant_id,
                plan_id=plan.id,
                status="active",
                starts_at=now,
                expires_at=expires_at,
                source_reference=source_reference,
            )
            return TenantSubscriptionSummary(
                subscription_id=sub.id,
                tenant_id=tenant_id,
                status="active",
                starts_at=sub.starts_at,
                expires_at=sub.expires_at,
                plan=_plan_row_to_summary(plan),
            )

    async def provision_default_free_subscription(
        self,
        session: AsyncSession,
        tenant: Tenant,
        user: User,
        now: datetime,
    ) -> None:
        """Registration hook: bind configured 'free' plan if present in DB."""
        _ = user
        repo = SubscriptionRepository(session)
        free_plan = await repo.get_plan_by_code("free")
        if free_plan is None or not free_plan.is_active:
            return
        await repo.create_subscription(
            tenant_id=tenant.id,
            plan_id=free_plan.id,
            status="active",
            starts_at=now,
            expires_at=None,
            source_reference="signup_default_free",
        )

    async def get_tenant_subscription(
        self, tenant_id: UUID
    ) -> TenantSubscriptionSummary | None:
        now = self._clock().astimezone(UTC)
        async with self._read_session_factory() as session:
            pair = await SubscriptionRepository(session).get_latest_effective_subscription(tenant_id)
        if pair is None:
            return None
        sub, plan = pair
        status = cast(SubscriptionStatus, sub.status)
        if status == "active" and sub.expires_at is not None and sub.expires_at <= now:
            async with self._session_factory() as session:
                repo = SubscriptionRepository(session)
                current = await repo.get_latest_effective_subscription(tenant_id)
                if current is None:
                    return None
                sub, plan = current
                status = cast(SubscriptionStatus, sub.status)
                if status == "active" and sub.expires_at is not None and sub.expires_at <= now:
                    await repo.expire_or_cancel_previous(tenant_id=tenant_id, new_status="expired", now=now)
                    status = "expired"
        return TenantSubscriptionSummary(
            subscription_id=sub.id, tenant_id=tenant_id, status=status, starts_at=sub.starts_at,
            expires_at=sub.expires_at, plan=_plan_row_to_summary(plan),
        )

    async def resolve_entitlements(
        self, tenant_id: UUID
    ) -> ResolvedEntitlementSnapshot:
        sub = await self.get_tenant_subscription(tenant_id)
        if self._request_scoped:
            self._search_subscription = sub
        if sub is None:
            return _fail_closed_entitlements()
        return _plan_to_entitlements(sub.plan, status=sub.status)

    async def ensure_quota_available(
        self,
        actor: AuthenticatedActor,
        *,
        operation_kind: UsageOperationKind,
        units: int = 1,
    ) -> None:
        """Fail closed before executing paid/AI work if subscription or quota is exhausted."""
        entitlements = await self.resolve_entitlements(actor.tenant_id)
        if entitlements.subscription_status != "active":
            raise SubscriptionExpiredError()
        daily_limit: int | None = getattr(entitlements, _OPERATION_LIMIT_FIELD[operation_kind])
        if operation_kind == "upstream_refresh" and actor.role == "admin" and entitlements.plan_code == "acceptance":
            daily_limit = None
        if daily_limit is None:
            return
        usage_day = self._clock().astimezone(UTC).date()
        async with self._session_factory() as session:
            used = await UsageMeteringRepository(session).get_daily_used(
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                usage_day_utc=usage_day,
                operation_kind=operation_kind,
            )
        if used + units > daily_limit:
            err_cls = _OPERATION_ERROR_CLS.get(operation_kind, SearchQuotaExceededError)
            raise err_cls()

    async def consume_customer_quota(
        self,
        actor: AuthenticatedActor,
        *,
        operation_kind: UsageOperationKind,
        idempotency_key: str,
        units: int = 1,
        upstream_requests_made: int = 0,
        ai_requests_made: int = 0,
        provider_name: str | None = None,
        upstream_provider_quota_remaining: int | None = None,
        reject_duplicate: bool = False,
        reserve_search: bool = False,
    ) -> QuotaConsumptionResult:
        """Enforce customer subscription limits separately from upstream provider quota."""
        if (
            upstream_provider_quota_remaining is not None
            and upstream_provider_quota_remaining < max(1, upstream_requests_made)
        ):
            raise UpstreamProviderQuotaExhaustedError()

        if operation_kind == "search" and units == 1:
            result = await self._meter_search(actor, idempotency_key, reserve_search)
            if result.duplicate_replayed and reject_duplicate:
                raise DuplicateIdempotencyKeyError()
            return result

        entitlements = await self.resolve_entitlements(actor.tenant_id)
        if entitlements.subscription_status != "active":
            raise SubscriptionExpiredError()

        limit_field = _OPERATION_LIMIT_FIELD[operation_kind]
        daily_limit: int | None = getattr(entitlements, limit_field)
        if operation_kind == "upstream_refresh" and actor.role == "admin" and entitlements.plan_code == "acceptance":
            daily_limit = None
        now = self._clock().astimezone(UTC)
        usage_day = now.date()

        async with self._session_factory() as session:
            allowed, replayed, used = await UsageMeteringRepository(
                session
            ).consume_quota_atomically(
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                usage_day_utc=usage_day,
                operation_kind=operation_kind,
                daily_limit=daily_limit,
                idempotency_key=idempotency_key,
                units=units,
                upstream_requests_made=upstream_requests_made,
                ai_requests_made=ai_requests_made,
                provider_name=provider_name,
                recorded_at=now,
            )
        if replayed and reject_duplicate:
            raise DuplicateIdempotencyKeyError()
        if not allowed:
            err_cls = _OPERATION_ERROR_CLS.get(operation_kind, SearchQuotaExceededError)
            raise err_cls()

        remaining = max(0, daily_limit - used) if daily_limit is not None else None
        return QuotaConsumptionResult(
            operation_kind=operation_kind,
            usage_day_utc=usage_day,
            used_today=used,
            daily_limit=daily_limit,
            remaining_today=remaining,
            duplicate_replayed=replayed,
        )

    @asynccontextmanager
    async def metered_local_search(
        self, actor: AuthenticatedActor, key: str,
    ) -> AsyncIterator[AsyncSession]:
        """Commit the successful local read and its charge together. No Gateway I/O occurs here."""
        async with self._session_factory() as session:
            await self._meter_search(actor, key, reserve=False, local_session=session)
            yield session

    async def _meter_search(
        self, actor: AuthenticatedActor, key: str, reserve: bool, *, local_session: AsyncSession | None = None,
    ) -> QuotaConsumptionResult:
        sub, self._search_subscription = self._search_subscription, None
        if sub is None or sub.tenant_id != actor.tenant_id or (
            sub.expires_at is not None and sub.expires_at <= self._clock().astimezone(UTC)
        ):
            sub = await self.get_tenant_subscription(actor.tenant_id)
        if sub is None or sub.status != "active":
            raise SubscriptionExpiredError()
        now = self._clock().astimezone(UTC)
        start, end = _search_period(sub, now)
        cycle = sub.plan.cycle_search_limit is not None
        limit = sub.plan.cycle_search_limit if cycle else sub.plan.daily_search_limit
        used = None
        if self._request_scoped and (reserve or local_session is not None):
            reader = nullcontext(local_session) if local_session is not None else self._read_session_factory()
            async with reader as session:
                used = await UsageMeteringRepository(session).charged_search_usage(
                    actor.tenant_id, actor.user_id, key, start, end,
                )
        token = None
        status = "replay"
        if used is None:
            writer = nullcontext(local_session) if local_session is not None else self._session_factory()
            async with writer as session:
                repo = UsageMeteringRepository(session)
                status, token, used = await repo.reserve_search(
                    actor.tenant_id, actor.user_id, key, start, end, now, limit,
                    charge_local=local_session is not None,
                )
                if status == "pending":
                    raise DuplicateIdempotencyKeyError()
                if status == "exhausted":
                    error = SearchQuotaExceededError()
                    error.message = f"Còn 0 lượt tìm kiếm. Hạn mức được cấp lại lúc {end:%H:%M ngày %d/%m/%Y} UTC."
                    raise error
                if token is not None and not reserve:
                    await repo.finish_search(token, success=True)
        return QuotaConsumptionResult(operation_kind="search", usage_day_utc=now.date(),
            used_today=used, remaining_today=max(0, limit - used) if limit is not None else None,
            daily_limit=sub.plan.daily_search_limit, duplicate_replayed=status == "replay",
            reservation_id=token if reserve else None, uses_cycle=cycle)

    async def finish_search(self, token: UUID, *, success: bool) -> None:
        async with self._session_factory() as session:
            await UsageMeteringRepository(session).finish_search(token, success=success)

    async def get_usage_summary(self, actor: AuthenticatedActor) -> WorkspaceUsageSummary:
        now = self._clock().astimezone(UTC)
        usage_day = now.date()
        entitlements = await self.resolve_entitlements(actor.tenant_id)
        async with self._session_factory() as session:
            used_map = await UsageMeteringRepository(session).list_daily_usage_map(
                tenant_id=actor.tenant_id, user_id=actor.user_id, usage_day_utc=usage_day
            )

        cycle_used = None
        cycle_end = None
        if entitlements.cycle_search_limit is not None:
            sub = await self.get_tenant_subscription(actor.tenant_id)
            if sub is not None:
                start, end = _search_period(sub, now)
                async with self._session_factory() as session:
                    cycle_used = await UsageMeteringRepository(session).period_search_usage(
                        actor.tenant_id, actor.user_id, start, end,
                    )
                cycle_end = end
        items: list[OperationUsageSummary] = []
        for op_kind, limit_field in _OPERATION_LIMIT_FIELD.items():
            used = used_map.get(op_kind, 0)
            limit = cast(int | None, getattr(entitlements, limit_field))
            rem = max(0, limit - used) if limit is not None else None
            items.append(
                OperationUsageSummary(
                    operation_kind=op_kind,
                    used_today=used,
                    daily_limit=limit,
                    remaining_today=rem,
                    cycle_used=cycle_used if op_kind == "search" else None,
                    cycle_limit=entitlements.cycle_search_limit if op_kind == "search" else None,
                    cycle_resets_at=cycle_end if op_kind == "search" else None,
                )
            )
        return WorkspaceUsageSummary(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            usage_day_utc=usage_day,
            plan_code=entitlements.plan_code,
            operations=tuple(items),
        )

    @staticmethod
    def activate_or_extend_subscription_in_session(
        *,
        existing: TenantSubscriptionRow | None,
        plan: SubscriptionPlanRow,
        now: datetime,
    ) -> tuple[datetime, datetime]:
        base = (
            existing.expires_at
            if existing is not None
            and existing.status == "active"
            and existing.expires_at is not None
            and existing.expires_at > now
            else now
        )
        new_expiry = base + timedelta(days=plan.billing_cycle_days)
        return now, new_expiry
