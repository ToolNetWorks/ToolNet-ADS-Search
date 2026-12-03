"""PostgreSQL repositories for subscription plans, usage metering, payments, and downloads (TASK 16)."""

from __future__ import annotations

import asyncio
import hashlib
from collections import defaultdict
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import Select, and_, delete, func, literal, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.session import session_transaction
from backend.app.models.subscription import (
    MediaDownloadLedgerRow,
    PaymentTransactionRow,
    PaymentWebhookEventRow,
    SubscriptionPlanRow,
    TenantSubscriptionRow,
    UsageDailyCounterRow,
    UsageLedgerEntryRow,
)
from backend.app.repositories.base import affected_row_count
from backend.app.schemas.media_download import (
    MediaDeliveryMethod,
    MediaDownloadAssetKind,
    MediaDownloadConcurrencyError,
    MediaDownloadLedgerProtocol,
    MediaDownloadQuotaSnapshot,
    MediaDownloadRequestRecord,
    MediaDownloadUsageStats,
)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SubscriptionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_plan_by_code(self, plan_code: str) -> SubscriptionPlanRow | None:
        return await self.session.scalar(
            select(SubscriptionPlanRow).where(
                SubscriptionPlanRow.plan_code == plan_code.strip().casefold()
            )
        )

    async def get_plan_by_id(self, plan_id: UUID) -> SubscriptionPlanRow | None:
        return await self.session.scalar(
            select(SubscriptionPlanRow).where(SubscriptionPlanRow.id == plan_id)
        )

    async def list_plans(
        self, *, include_inactive: bool = False, include_private: bool = False
    ) -> list[SubscriptionPlanRow]:
        stmt = select(SubscriptionPlanRow)
        if not include_inactive:
            stmt = stmt.where(SubscriptionPlanRow.is_active.is_(True))
        if not include_private:
            stmt = stmt.where(SubscriptionPlanRow.is_public.is_(True))
        rows = await self.session.scalars(
            stmt.order_by(SubscriptionPlanRow.tier_order.asc(), SubscriptionPlanRow.plan_code.asc())
        )
        return list(rows.all())

    async def create_plan(self, values: Mapping[str, Any]) -> SubscriptionPlanRow:
        row = SubscriptionPlanRow(id=uuid4(), **dict(values))
        self.session.add(row)
        await self.session.flush()
        return row

    async def update_plan(
        self, plan_code: str, values: Mapping[str, Any]
    ) -> SubscriptionPlanRow | None:
        clean_code = plan_code.strip().casefold()
        if values:
            await self.session.execute(
                update(SubscriptionPlanRow)
                .where(SubscriptionPlanRow.plan_code == clean_code)
                .values(**dict(values), updated_at=_utc_now())
            )
        return await self.get_plan_by_code(clean_code)

    async def get_active_subscription(
        self, tenant_id: UUID
    ) -> tuple[TenantSubscriptionRow, SubscriptionPlanRow] | None:
        stmt = (
            select(TenantSubscriptionRow, SubscriptionPlanRow)
            .join(
                SubscriptionPlanRow,
                SubscriptionPlanRow.id == TenantSubscriptionRow.plan_id,
            )
            .where(
                TenantSubscriptionRow.tenant_id == tenant_id,
                TenantSubscriptionRow.status == "active",
            )
            .order_by(TenantSubscriptionRow.starts_at.desc(), TenantSubscriptionRow.id.desc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).first()
        if row is None:
            return None
        return row[0], row[1]

    async def get_latest_effective_subscription(
        self, tenant_id: UUID
    ) -> tuple[TenantSubscriptionRow, SubscriptionPlanRow] | None:
        stmt = (
            select(TenantSubscriptionRow, SubscriptionPlanRow)
            .join(
                SubscriptionPlanRow,
                SubscriptionPlanRow.id == TenantSubscriptionRow.plan_id,
            )
            .where(
                TenantSubscriptionRow.tenant_id == tenant_id,
                TenantSubscriptionRow.status != "canceled",
            )
            .order_by((TenantSubscriptionRow.status == "active").desc(),
                TenantSubscriptionRow.starts_at.desc(), TenantSubscriptionRow.id.desc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).first()
        if row is None:
            return None
        return row[0], row[1]

    async def create_subscription(
        self,
        *,
        tenant_id: UUID,
        plan_id: UUID,
        status: str,
        starts_at: datetime,
        expires_at: datetime | None,
        source_reference: str | None = None,
    ) -> TenantSubscriptionRow:
        row = TenantSubscriptionRow(
            id=uuid4(),
            tenant_id=tenant_id,
            plan_id=plan_id,
            status=status,
            starts_at=starts_at.astimezone(UTC),
            expires_at=expires_at.astimezone(UTC) if expires_at is not None else None,
            source_reference=source_reference,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def expire_or_cancel_previous(
        self,
        *,
        tenant_id: UUID,
        new_status: str,
        now: datetime,
        exclude_subscription_id: UUID | None = None,
    ) -> int:
        stmt = (
            update(TenantSubscriptionRow)
            .where(
                TenantSubscriptionRow.tenant_id == tenant_id,
                TenantSubscriptionRow.status == "active",
            )
            .values(
                status=new_status,
                canceled_at=now.astimezone(UTC) if new_status == "canceled" else None,
                updated_at=now.astimezone(UTC),
            )
        )
        if exclude_subscription_id is not None:
            stmt = stmt.where(TenantSubscriptionRow.id != exclude_subscription_id)
        res = await self.session.execute(stmt)
        return affected_row_count(res)

    async def extend_subscription_expiry(
        self,
        *,
        subscription_id: UUID,
        new_expires_at: datetime,
        now: datetime,
    ) -> TenantSubscriptionRow | None:
        await self.session.execute(
            update(TenantSubscriptionRow)
            .where(TenantSubscriptionRow.id == subscription_id)
            .values(
                expires_at=new_expires_at.astimezone(UTC),
                updated_at=now.astimezone(UTC),
            )
        )
        return await self.session.scalar(
            select(TenantSubscriptionRow).where(TenantSubscriptionRow.id == subscription_id)
        )


def _normalize_idempotency_key(idempotency_key: str) -> str:
    cleaned = idempotency_key.strip()
    if not cleaned:
        return uuid4().hex
    if len(cleaned) <= 128:
        return cleaned
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


class UsageMeteringRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def period_search_usage(
        self, tenant_id: UUID, user_id: UUID, start: datetime, end: datetime,
    ) -> int:
        rows = UsageLedgerEntryRow
        return int(await self.session.scalar(select(func.sum(rows.units_consumed)).where(
            rows.tenant_id == tenant_id, rows.user_id == user_id, rows.operation_kind == "search",
            rows.recorded_at >= start, rows.recorded_at < end,
        )) or 0)

    async def charged_search_usage(
        self, tenant_id: UUID, user_id: UUID, key: str, start: datetime, end: datetime,
    ) -> int | None:
        """Return cycle usage only for a settled reservation owned by this actor."""
        rows = UsageLedgerEntryRow
        owner = (rows.tenant_id == tenant_id, rows.user_id == user_id, rows.operation_kind == "search")
        normalized = _normalize_idempotency_key(key)
        # Settled reservations are immutable. Pending and new keys still serialize admission.
        charged = select(rows.id).where(*owner, rows.idempotency_key == normalized, rows.outcome == "charged")
        usage = select(func.coalesce(func.sum(rows.units_consumed), 0)).where(
            *owner, rows.recorded_at >= start, rows.recorded_at < end,
        ).scalar_subquery()
        return await self.session.scalar(select(usage).where(charged.exists()))

    async def reserve_search(
        self, tenant_id: UUID, user_id: UUID, key: str, start: datetime, end: datetime,
        now: datetime, limit: int | None, *, charge_local: bool = False,
    ) -> tuple[str, UUID | None, int]:
        """Serialize admission, then release the transaction before any Gateway I/O."""
        rows = UsageLedgerEntryRow
        owner = (rows.tenant_id == tenant_id, rows.user_id == user_id, rows.operation_kind == "search")
        normalized = _normalize_idempotency_key(key)
        lock = int.from_bytes(hashlib.sha256(f"search:{tenant_id}:{user_id}".encode()).digest()[:8], signed=True)
        owner_lock = select(func.pg_advisory_xact_lock(lock).label("acquired")).cte("search_lock")
        # Reclaim abandoned slots under the lock. Admission below starts a fresh
        # READ COMMITTED statement snapshot after any preceding owner has committed.
        cleanup = delete(rows).where(
            *owner, rows.outcome == "pending", rows.recorded_at < now - timedelta(minutes=15),
            select(owner_lock.c.acquired).exists(),
        ).cte("expired_slots")
        await self.session.execute(select(owner_lock.c.acquired).add_cte(cleanup))

        existing = select(rows.user_id, rows.outcome).where(
            rows.tenant_id == tenant_id, rows.operation_kind == "search", rows.idempotency_key == normalized,
        ).cte("previous_search")
        usage = select(
            func.coalesce(func.sum(rows.units_consumed), 0).label("used"),
            func.count().filter(rows.outcome == "pending").label("pending"),
        ).where(*owner, rows.recorded_at >= start, rows.recorded_at < end).cte("period_usage")
        token = uuid4()
        candidate = select(
            literal(token), literal(tenant_id), literal(user_id), literal("search"), literal(normalized),
            literal(now.date()), literal(int(charge_local)), literal(now, type_=rows.recorded_at.type),
            literal("charged" if charge_local else "pending"),
        ).select_from(usage).where(~select(existing.c.user_id).exists())
        if limit is not None:
            candidate = candidate.where(usage.c.used + usage.c.pending < limit)
        admitted = pg_insert(rows).from_select(
            ["id", "tenant_id", "user_id", "operation_kind", "idempotency_key", "usage_day_utc",
             "units_consumed", "recorded_at", "outcome"], candidate,
        ).on_conflict_do_nothing(
            index_elements=[rows.tenant_id, rows.operation_kind, rows.idempotency_key],
        ).returning(rows.id).cte("admitted")
        admission: Select[int, int, UUID | None, str | None, UUID | None] = select(
            usage.c.used, usage.c.pending, existing.c.user_id, existing.c.outcome, admitted.c.id,
        ).select_from(usage.outerjoin(existing, true()).outerjoin(admitted, true()))
        if charge_local:
            # A local-only search rolls back this counter and ledger entry together if its SELECT fails.
            counters = UsageDailyCounterRow
            daily = pg_insert(counters).from_select(
                ["id", "tenant_id", "user_id", "operation_kind", "usage_day_utc", "used_count"],
                select(literal(uuid4()), literal(tenant_id), literal(user_id), literal("search"),
                       literal(now.date()), literal(1)).select_from(admitted),
            ).on_conflict_do_update(
                index_elements=[counters.tenant_id, counters.user_id, counters.usage_day_utc, counters.operation_kind],
                set_={"used_count": counters.used_count + 1, "updated_at": now},
            )
            admission = admission.add_cte(daily.cte("charged_local"))
        used, pending, previous_user, outcome, admitted_id = (await self.session.execute(admission)).one()
        if admitted_id is not None:
            return "reserved", None if charge_local else admitted_id, used + 1
        if previous_user == user_id and outcome == "charged":
            return "replay", None, used
        if previous_user is not None or limit is None or used + pending < limit:
            return "pending", None, used
        return "exhausted", None, used

    async def finish_search(self, token: UUID, *, success: bool) -> None:
        rows = UsageLedgerEntryRow
        pending = (rows.id == token, rows.outcome == "pending")
        if not success:
            await self.session.execute(delete(rows).where(*pending))
            return
        # The conditional update emits a row once. Only that transition increments the counter.
        charged = update(rows).where(*pending).values(outcome="charged", units_consumed=1).returning(
            rows.tenant_id, rows.user_id, rows.usage_day_utc, rows.recorded_at,
        ).cte("charged_search")
        counters = UsageDailyCounterRow
        increment = pg_insert(counters).from_select(
            ["id", "tenant_id", "user_id", "operation_kind", "usage_day_utc", "used_count", "updated_at"],
            select(literal(uuid4()), charged.c.tenant_id, charged.c.user_id, literal("search"),
                   charged.c.usage_day_utc, literal(1), charged.c.recorded_at),
        )
        updated = await self.session.scalar(increment.on_conflict_do_update(
            index_elements=[counters.tenant_id, counters.user_id, counters.usage_day_utc, counters.operation_kind],
            set_={"used_count": counters.used_count + 1, "updated_at": increment.excluded.updated_at},
        ).returning(counters.id))
        if updated is not None:
            return
        if await self.session.scalar(select(rows.id).where(rows.id == token)) is None:
            raise RuntimeError("Search reservation expired")

    async def get_daily_used(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        usage_day_utc: date,
        operation_kind: str,
    ) -> int:
        val = await self.session.scalar(
            select(UsageDailyCounterRow.used_count).where(
                UsageDailyCounterRow.tenant_id == tenant_id,
                UsageDailyCounterRow.user_id == user_id,
                UsageDailyCounterRow.usage_day_utc == usage_day_utc,
                UsageDailyCounterRow.operation_kind == operation_kind,
            )
        )
        return int(val or 0)

    async def list_daily_usage_map(
        self, *, tenant_id: UUID, user_id: UUID, usage_day_utc: date
    ) -> dict[str, int]:
        rows = (
            await self.session.execute(
                select(
                    UsageDailyCounterRow.operation_kind,
                    UsageDailyCounterRow.used_count,
                ).where(
                    UsageDailyCounterRow.tenant_id == tenant_id,
                    UsageDailyCounterRow.user_id == user_id,
                    UsageDailyCounterRow.usage_day_utc == usage_day_utc,
                )
            )
        ).all()
        return {str(r[0]): int(r[1]) for r in rows}

    async def consume_quota_atomically(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        usage_day_utc: date,
        operation_kind: str,
        daily_limit: int | None,
        idempotency_key: str,
        units: int,
        upstream_requests_made: int,
        ai_requests_made: int,
        provider_name: str | None,
        recorded_at: datetime,
    ) -> tuple[bool, bool, int]:
        """Atomically record idempotent usage and increment bounded counter.

        Returns ``(allowed, duplicate_replayed, new_used_count)``.
        """
        # Serialize the idempotency check and write across API/worker processes.
        normalized_key = _normalize_idempotency_key(idempotency_key)
        lock_key = int.from_bytes(
            hashlib.sha256(
                f"{tenant_id}:{operation_kind}:{normalized_key}".encode()
            ).digest()[:8],
            signed=True,
        )
        await self.session.execute(select(func.pg_advisory_xact_lock(lock_key)))
        existing = await self.session.scalar(
            select(UsageLedgerEntryRow).where(
                UsageLedgerEntryRow.tenant_id == tenant_id,
                UsageLedgerEntryRow.operation_kind == operation_kind,
                UsageLedgerEntryRow.idempotency_key == normalized_key,
            )
        )
        if existing is not None:
            used = await self.get_daily_used(
                tenant_id=tenant_id,
                user_id=user_id,
                usage_day_utc=usage_day_utc,
                operation_kind=operation_kind,
            )
            return True, True, used

        if daily_limit == 0:
            return False, False, 0

        utc_now = recorded_at.astimezone(UTC)
        # Ensure counter row exists atomically without race errors
        await self.session.execute(
            pg_insert(UsageDailyCounterRow)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                user_id=user_id,
                usage_day_utc=usage_day_utc,
                operation_kind=operation_kind,
                used_count=0,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    UsageDailyCounterRow.tenant_id,
                    UsageDailyCounterRow.user_id,
                    UsageDailyCounterRow.usage_day_utc,
                    UsageDailyCounterRow.operation_kind,
                ]
            )
        )

        # Atomic compare-and-increment respecting daily_limit
        conds = [
            UsageDailyCounterRow.tenant_id == tenant_id,
            UsageDailyCounterRow.user_id == user_id,
            UsageDailyCounterRow.usage_day_utc == usage_day_utc,
            UsageDailyCounterRow.operation_kind == operation_kind,
        ]
        if daily_limit is not None:
            conds.append(UsageDailyCounterRow.used_count + units <= daily_limit)

        new_count = await self.session.scalar(
            update(UsageDailyCounterRow)
            .where(and_(*conds))
            .values(
                used_count=UsageDailyCounterRow.used_count + units,
                updated_at=utc_now,
            )
            .returning(UsageDailyCounterRow.used_count)
        )
        if new_count is None:
            current = await self.get_daily_used(
                tenant_id=tenant_id,
                user_id=user_id,
                usage_day_utc=usage_day_utc,
                operation_kind=operation_kind,
            )
            return False, False, current

        ledger_row = UsageLedgerEntryRow(
            id=uuid4(),
            tenant_id=tenant_id,
            user_id=user_id,
            usage_day_utc=usage_day_utc,
            operation_kind=operation_kind,
            idempotency_key=normalized_key,
            units_consumed=units,
            upstream_requests_made=upstream_requests_made,
            ai_requests_made=ai_requests_made,
            provider_name=provider_name,
            outcome="charged",
            recorded_at=utc_now,
        )
        self.session.add(ledger_row)
        try:
            await self.session.flush()
        except IntegrityError:
            return True, True, int(new_count)
        return True, False, int(new_count)

    async def list_ledger_entries(
        self, *, tenant_id: UUID | None = None, limit: int = 100
    ) -> list[UsageLedgerEntryRow]:
        stmt = select(UsageLedgerEntryRow)
        if tenant_id is not None:
            stmt = stmt.where(UsageLedgerEntryRow.tenant_id == tenant_id)
        rows = await self.session.scalars(
            stmt.order_by(UsageLedgerEntryRow.recorded_at.desc()).limit(limit)
        )
        return list(rows.all())


class PaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_transaction(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        plan_id: UUID,
        order_code: str,
        provider: str,
        amount_expected: Decimal,
        currency: str,
        expires_at: datetime,
    ) -> PaymentTransactionRow:
        row = PaymentTransactionRow(
            id=uuid4(),
            tenant_id=tenant_id,
            user_id=user_id,
            plan_id=plan_id,
            order_code=order_code,
            provider=provider,
            amount_expected=amount_expected,
            currency=currency,
            status="pending",
            expires_at=expires_at.astimezone(UTC),
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def get_by_order_code(self, order_code: str) -> PaymentTransactionRow | None:
        return await self.session.scalar(
            select(PaymentTransactionRow).where(
                PaymentTransactionRow.order_code == order_code.strip()
            )
        )

    async def list_transactions(
        self, *, tenant_id: UUID | None = None, limit: int = 100
    ) -> list[PaymentTransactionRow]:
        stmt = select(PaymentTransactionRow)
        if tenant_id is not None:
            stmt = stmt.where(PaymentTransactionRow.tenant_id == tenant_id)
        rows = await self.session.scalars(
            stmt.order_by(PaymentTransactionRow.created_at.desc()).limit(limit)
        )
        return list(rows.all())

    async def record_webhook_event_if_new(
        self,
        *,
        provider: str,
        external_event_id: str,
        order_code: str | None,
        processing_status: str,
        amount_received: Decimal | None,
        summary_payload: dict[str, Any],
        error_reason: str | None,
        received_at: datetime,
    ) -> bool:
        """Insert webhook idempotency record cleanly; returns False if duplicate event."""
        stmt = (
            pg_insert(PaymentWebhookEventRow)
            .values(
                id=uuid4(),
                provider=provider,
                external_event_id=external_event_id,
                order_code=order_code,
                processing_status=processing_status,
                amount_received=amount_received,
                summary_payload=summary_payload,
                error_reason=error_reason,
                received_at=received_at.astimezone(UTC),
            )
            .on_conflict_do_nothing(
                index_elements=[
                    PaymentWebhookEventRow.provider,
                    PaymentWebhookEventRow.external_event_id,
                ]
            )
            .returning(PaymentWebhookEventRow.id)
        )
        inserted = await self.session.scalar(stmt)
        return inserted is not None

    async def list_webhook_events(self, *, limit: int = 100) -> list[PaymentWebhookEventRow]:
        rows = await self.session.scalars(
            select(PaymentWebhookEventRow)
            .order_by(PaymentWebhookEventRow.received_at.desc())
            .limit(limit)
        )
        return list(rows.all())


class _PostgresLease:
    def __init__(self, counter: dict[tuple[UUID, UUID], int], key: tuple[UUID, UUID]) -> None:
        self._counter = counter
        self._key = key
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            current = self._counter.get(self._key, 0)
            if current <= 1:
                self._counter.pop(self._key, None)
            else:
                self._counter[self._key] = current - 1


class PostgresMediaDownloadLedger(MediaDownloadLedgerProtocol):
    """PostgreSQL-backed TASK 04.4 download quota & audit ledger for TASK 16/18."""

    def __init__(self, *, session_factory: SessionFactory | None = None) -> None:
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._active_slots: dict[tuple[UUID, UUID], int] = {}
        self._lock = asyncio.Lock()

    async def acquire_slot(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        max_concurrent_requests: int | None,
    ) -> _PostgresLease:
        key = (tenant_id, user_id)
        async with self._lock:
            active = self._active_slots.get(key, 0)
            if max_concurrent_requests is not None and active >= max_concurrent_requests:
                raise MediaDownloadConcurrencyError()
            self._active_slots[key] = active + 1
            return _PostgresLease(self._active_slots, key)

    async def count_daily_authorized(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        usage_day_utc: date,
    ) -> int:
        async with self._session_factory() as session:
            val = await session.scalar(
                select(func.count())
                .select_from(MediaDownloadLedgerRow)
                .where(
                    MediaDownloadLedgerRow.tenant_id == tenant_id,
                    MediaDownloadLedgerRow.user_id == user_id,
                    MediaDownloadLedgerRow.usage_day_utc == usage_day_utc,
                    MediaDownloadLedgerRow.event_type == "authorized",
                    MediaDownloadLedgerRow.counted_against_quota.is_(True),
                )
            )
            return int(val or 0)

    async def record_authorized_request(
        self,
        record: MediaDownloadRequestRecord,
        *,
        daily_limit: int | None,
    ) -> MediaDownloadQuotaSnapshot:
        async with self._session_factory() as session:
            if record.counted_against_quota:
                await session.execute(
                    pg_insert(MediaDownloadLedgerRow).values(
                        id=record.request_id,
                        tenant_id=record.tenant_id,
                        user_id=record.user_id,
                        event_type="authorized",
                        provider=record.provider,
                        library_id=record.library_id,
                        asset_kind=record.asset_kind,
                        delivery_method=record.delivery_method,
                        media_host=record.media_host,
                        usage_day_utc=record.usage_day_utc,
                        counted_against_quota=True,
                        client_completion_status=record.client_completion_status,
                        requested_at=record.requested_at.astimezone(UTC),
                    )
                )
            used_today = await session.scalar(
                select(func.count())
                .select_from(MediaDownloadLedgerRow)
                .where(
                    MediaDownloadLedgerRow.tenant_id == record.tenant_id,
                    MediaDownloadLedgerRow.user_id == record.user_id,
                    MediaDownloadLedgerRow.usage_day_utc == record.usage_day_utc,
                    MediaDownloadLedgerRow.event_type == "authorized",
                    MediaDownloadLedgerRow.counted_against_quota.is_(True),
                )
            )
            used = int(used_today or 0)
            remaining = max(0, daily_limit - used) if daily_limit is not None else None
            return MediaDownloadQuotaSnapshot(
                tenant_id=record.tenant_id,
                user_id=record.user_id,
                usage_day_utc=record.usage_day_utc,
                authorized_requests_today=used,
                daily_limit=daily_limit,
                remaining_requests=remaining,
            )

    async def record_pre_auth_rejection(
        self,
        *,
        reason_code: str,
        provider: str | None = None,
        recorded_at: datetime | None = None,
    ) -> None:
        now = (recorded_at or _utc_now()).astimezone(UTC)
        async with self._session_factory() as session:
            session.add(
                MediaDownloadLedgerRow(
                    id=uuid4(),
                    tenant_id=None,
                    user_id=None,
                    event_type="pre_auth_rejected",
                    provider=(provider or "unknown")[:64],
                    library_id="pre_auth",
                    asset_kind="image",
                    delivery_method="DIRECT_CDN_DOWNLOAD",
                    media_host="unknown",
                    usage_day_utc=now.date(),
                    counted_against_quota=False,
                    client_completion_status="aborted_before_authorize",
                    reason_code=reason_code[:64],
                    requested_at=now,
                )
            )
            await session.flush()

    async def mark_client_completed(
        self,
        *,
        request_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
    ) -> bool:
        async with self._session_factory() as session:
            res = await session.execute(
                update(MediaDownloadLedgerRow)
                .where(
                    MediaDownloadLedgerRow.id == request_id,
                    MediaDownloadLedgerRow.tenant_id == tenant_id,
                    MediaDownloadLedgerRow.user_id == user_id,
                    MediaDownloadLedgerRow.event_type == "authorized",
                )
                .values(client_completion_status="reported_by_client")
            )
            return affected_row_count(res) > 0

    async def get_usage_stats(self, *, tenant_id: UUID | None = None) -> MediaDownloadUsageStats:
        async with self._session_factory() as session:
            stmt = select(MediaDownloadLedgerRow)
            if tenant_id is not None:
                stmt = stmt.where(MediaDownloadLedgerRow.tenant_id == tenant_id)
            rows = list((await session.scalars(stmt.limit(5000))).all())

        authorized = 0
        completions = 0
        rejections = 0
        by_method: dict[MediaDeliveryMethod, int] = defaultdict(int)
        by_kind: dict[MediaDownloadAssetKind, int] = defaultdict(int)
        by_provider: dict[str, int] = defaultdict(int)
        by_reason: dict[str, int] = defaultdict(int)

        for r in rows:
            if r.event_type == "pre_auth_rejected":
                rejections += 1
                if r.reason_code:
                    by_reason[r.reason_code] += 1
                continue
            authorized += 1
            if r.client_completion_status == "reported_by_client":
                completions += 1
            method = cast(Literal["DIRECT_CDN_DOWNLOAD", "HTTP_302_REDIRECT"], r.delivery_method)
            kind = cast(Literal["video", "image", "thumbnail"], r.asset_kind)
            by_method[method] += 1
            by_kind[kind] += 1
            by_provider[r.provider] += 1

        return MediaDownloadUsageStats(
            authorized_requests_granted=authorized,
            reported_client_completions=completions,
            rejected_before_authorization=rejections,
            by_delivery_method=dict(by_method),
            by_asset_kind=dict(by_kind),
            by_provider=dict(by_provider),
            by_reason_code=dict(by_reason),
        )
