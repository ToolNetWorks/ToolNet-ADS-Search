"""Instance-scoped offline quota, concurrency, and request ledger for TASK 04.4."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from uuid import UUID

from backend.app.schemas.media_download import (
    MediaDeliveryMethod,
    MediaDownloadAssetKind,
    MediaDownloadQuotaSnapshot,
    MediaDownloadRequestRecord,
    MediaDownloadUsageStats,
)
from backend.app.services.media.downloads.exceptions import (
    MediaDownloadConcurrencyError,
    MediaDownloadQuotaExceededError,
)


class _InMemoryLease:
    """Idempotent concurrency slot release handle for one active actor."""

    def __init__(self, ledger: InMemoryMediaDownloadLedger, actor_key: tuple[UUID, UUID]) -> None:
        self._ledger = ledger
        self._actor_key = actor_key
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        self._ledger._release_slot(self._actor_key)


class InMemoryMediaDownloadLedger:
    """In-memory implementation of MediaDownloadLedgerProtocol for pre-TASK-16 tests.

    Tracks `authorized_requests_granted` separately from `reported_client_completions`
    because direct CDN downloads and HTTP 302 redirects bypass VPS media proxying.
    """

    def __init__(self) -> None:
        self._active_slots: dict[tuple[UUID, UUID], int] = {}
        self._daily_counts: dict[tuple[UUID, UUID, date], int] = {}
        self._records: dict[UUID, MediaDownloadRequestRecord] = {}
        self._rejections: list[tuple[str, str | None]] = []

    def _release_slot(self, actor_key: tuple[UUID, UUID]) -> None:
        current = self._active_slots.get(actor_key, 0)
        if current <= 1:
            self._active_slots.pop(actor_key, None)
        else:
            self._active_slots[actor_key] = current - 1

    async def acquire_slot(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        max_concurrent_requests: int | None,
    ) -> _InMemoryLease:
        actor_key = (tenant_id, user_id)
        current = self._active_slots.get(actor_key, 0)
        if max_concurrent_requests is not None and current >= max_concurrent_requests:
            raise MediaDownloadConcurrencyError()
        self._active_slots[actor_key] = current + 1
        return _InMemoryLease(self, actor_key)

    async def count_daily_authorized(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        usage_day_utc: date,
    ) -> int:
        return self._daily_counts.get((tenant_id, user_id, usage_day_utc), 0)

    async def record_authorized_request(
        self,
        record: MediaDownloadRequestRecord,
        *,
        daily_limit: int | None,
    ) -> MediaDownloadQuotaSnapshot:
        day_key = (record.tenant_id, record.user_id, record.usage_day_utc)
        current = self._daily_counts.get(day_key, 0)
        if daily_limit is not None and current >= daily_limit:
            raise MediaDownloadQuotaExceededError()
        new_count = current + 1 if record.counted_against_quota else current
        self._daily_counts[day_key] = new_count
        self._records[record.request_id] = record
        remaining = max(0, daily_limit - new_count) if daily_limit is not None else None
        return MediaDownloadQuotaSnapshot(
            tenant_id=record.tenant_id,
            user_id=record.user_id,
            usage_day_utc=record.usage_day_utc,
            authorized_requests_today=new_count,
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
        del recorded_at
        self._rejections.append((reason_code, provider.casefold() if provider else None))

    async def mark_client_completed(
        self,
        *,
        request_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
    ) -> bool:
        existing = self._records.get(request_id)
        if (
            existing is None
            or existing.tenant_id != tenant_id
            or existing.user_id != user_id
        ):
            return False
        if existing.client_completion_status == "reported_by_client":
            return True
        self._records[request_id] = existing.model_copy(
            update={"client_completion_status": "reported_by_client"}
        )
        return True

    async def get_usage_stats(
        self, *, tenant_id: UUID | None = None
    ) -> MediaDownloadUsageStats:
        records = [
            item
            for item in self._records.values()
            if tenant_id is None or item.tenant_id == tenant_id
        ]
        by_delivery: Counter[MediaDeliveryMethod] = Counter(
            item.delivery_method for item in records
        )
        by_kind: Counter[MediaDownloadAssetKind] = Counter(
            item.asset_kind for item in records
        )
        by_provider: Counter[str] = Counter(item.provider for item in records)
        by_reason: Counter[str] = Counter(
            reason_code for reason_code, _ in self._rejections
        )
        completed = sum(
            1 for item in records if item.client_completion_status == "reported_by_client"
        )
        return MediaDownloadUsageStats(
            authorized_requests_granted=len(records),
            reported_client_completions=completed,
            rejected_before_authorization=len(self._rejections),
            by_delivery_method=dict(by_delivery),
            by_asset_kind=dict(by_kind),
            by_provider=dict(by_provider),
            by_reason_code=dict(by_reason),
        )
