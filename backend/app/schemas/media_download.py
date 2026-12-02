"""Shared ownership, entitlement, quota ledger, and UI integration contracts (TASK 04.4).

Prepared for TASK 16 (Subscription & Usage Limits), TASK 17 (Customer Dashboard /
ADS Card / ADS Detail / Favorites), and TASK 18 (Admin quota & request statistics).
All delivery is strictly ultra-lightweight (`DIRECT_CDN_DOWNLOAD` or `HTTP_302_REDIRECT`):
no VPS media streaming proxy, temp files, FFmpeg transcoding, Neon/R2 blob storage,
or background download workers.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from backend.app.core.exceptions import RateLimitError


class MediaDownloadConcurrencyError(RateLimitError):
    code = "DOWNLOAD_CONCURRENCY_LIMIT_EXCEEDED"
    status_code = 429
    message = "Concurrent media download request limit exceeded"


MediaDeliveryMethod = Literal["DIRECT_CDN_DOWNLOAD", "HTTP_302_REDIRECT"]
MediaDownloadAssetKind = Literal["video", "image", "thumbnail"]
MediaUrlClassification = Literal[
    "direct_video_url",
    "direct_image_url",
    "thumbnail_url",
    "snapshot_url",
    "social_post_or_reel_url",
    "invalid_or_unsafe_url",
]
ClientDownloadCompletionState = Literal[
    "unknown_external_cdn",
    "reported_by_client",
    "aborted_before_authorize",
]


class MediaDownloadEntitlementSpec(BaseModel):
    """Configurable server-side download entitlement snapshot for TASK 16/18.

    Subscription tier pricing and production limits are injected via configuration,
    never hardcoded as product pricing constants.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_code: str = Field(default="pending_task_16", min_length=1, max_length=64)
    can_download_image: bool = True
    can_download_video: bool = True
    can_download_thumbnail: bool = True
    can_refresh_expired_media_url: bool = False
    daily_download_request_limit: int | None = Field(default=None, ge=0, le=1_000_000)
    max_declared_bytes: int | None = Field(default=None, ge=1, le=1_073_741_824)
    max_concurrent_requests: int | None = Field(default=None, ge=1, le=64)


class MediaDownloadActorContext(BaseModel):
    """Tenant & user ownership boundary resolved before authorizing media downloads."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    user_id: UUID
    role: Literal["customer", "admin"] = "customer"
    entitlements: MediaDownloadEntitlementSpec = Field(
        default_factory=MediaDownloadEntitlementSpec
    )


class MediaDownloadRequestRecord(BaseModel):
    """Audit/statistics record distinguishing authorized requests from client file completions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: UUID
    tenant_id: UUID
    user_id: UUID
    provider: str = Field(min_length=1, max_length=64)
    library_id: str = Field(min_length=1, max_length=128)
    asset_kind: MediaDownloadAssetKind
    delivery_method: MediaDeliveryMethod
    media_host: str = Field(min_length=1, max_length=253)
    requested_at: AwareDatetime
    usage_day_utc: date
    counted_against_quota: bool = True
    client_completion_status: ClientDownloadCompletionState = "unknown_external_cdn"

    @field_validator("provider", "media_host")
    @classmethod
    def normalize_lower(cls, value: str) -> str:
        return value.strip().casefold()


class MediaDownloadQuotaSnapshot(BaseModel):
    """Remaining daily authorized request budget for one actor on one UTC day."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    user_id: UUID
    usage_day_utc: date
    authorized_requests_today: int = Field(ge=0)
    daily_limit: int | None = Field(default=None, ge=0)
    remaining_requests: int | None = Field(default=None, ge=0)


class MediaDownloadUsageStats(BaseModel):
    """TASK 18 Admin statistics explicitly separating granted requests from client completions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    authorized_requests_granted: int = Field(default=0, ge=0)
    reported_client_completions: int = Field(default=0, ge=0)
    rejected_before_authorization: int = Field(default=0, ge=0)
    by_delivery_method: dict[MediaDeliveryMethod, int] = Field(default_factory=dict)
    by_asset_kind: dict[MediaDownloadAssetKind, int] = Field(default_factory=dict)
    by_provider: dict[str, int] = Field(default_factory=dict)
    by_reason_code: dict[str, int] = Field(default_factory=dict)
    counts_note: str = (
        "authorized_requests_granted measures backend authorization/redirect grants only; "
        "backend never proxies media bytes so actual client CDN completion may differ."
    )


class MediaDownloadLease(Protocol):
    """Concurrency lease handle released after authorization dispatch completes."""

    def release(self) -> None: ...


class MediaDownloadLedgerProtocol(Protocol):
    """Persistence boundary for TASK 16/18 quota & authorized-request accounting."""

    async def acquire_slot(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        max_concurrent_requests: int | None,
    ) -> MediaDownloadLease: ...

    async def count_daily_authorized(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        usage_day_utc: date,
    ) -> int: ...

    async def record_authorized_request(
        self,
        record: MediaDownloadRequestRecord,
        *,
        daily_limit: int | None,
    ) -> MediaDownloadQuotaSnapshot: ...

    async def record_pre_auth_rejection(
        self,
        *,
        reason_code: str,
        provider: str | None = None,
        recorded_at: datetime | None = None,
    ) -> None: ...

    async def mark_client_completed(
        self,
        *,
        request_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
    ) -> bool: ...

    async def get_usage_stats(self, *, tenant_id: UUID | None = None) -> MediaDownloadUsageStats: ...
