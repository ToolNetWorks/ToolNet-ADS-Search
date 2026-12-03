"""Pydantic schemas for Admin Dashboard, Benchmark CRUD, Policy Config & Audit Trail (TASK 18)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from backend.app.schemas.media_download import MediaDownloadUsageStats
from backend.app.schemas.metrics import Currency, GeographicScope, MetricAmount
from backend.app.services.analytics.estimation.schemas import (
    BenchmarkConfidenceLevel,
    BenchmarkDataSourceType,
    BenchmarkKind,
    MetricBenchmark,
)


class BenchmarkCreateRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    kind: BenchmarkKind
    geographic_scope: GeographicScope
    platform: str = Field(default="meta", pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    media_type: Literal["image", "video", "mixed"] | None = None
    currency: Currency | None = None
    industry: str | None = Field(default=None, min_length=1, max_length=120)
    ad_objective: str | None = Field(default=None, min_length=1, max_length=120)
    publisher_platform: str | None = Field(default=None, min_length=1, max_length=64)
    budget_basis: Literal["per_ad_day", "shared_campaign_day"] | None = None
    conversion_basis: Literal["clicks", "reach"] | None = None
    rate_unit: Literal["fraction", "percent"] = "fraction"
    lower_bound: MetricAmount | None = None
    upper_bound: MetricAmount | None = None
    conservative_value: MetricAmount | None = None
    optimistic_value: MetricAmount | None = None
    base_value: MetricAmount | None = None
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    source_reference: str = Field(min_length=1, max_length=500)
    methodology: str = Field(min_length=1, max_length=2000)
    benchmark_version: str = Field(min_length=1, max_length=64)
    configuration_version: str = Field(min_length=1, max_length=64)
    verified: bool = False
    data_source_type: BenchmarkDataSourceType = "ADMIN_CONFIGURED"
    sample_size: int | None = Field(default=None, ge=1)
    confidence_level: BenchmarkConfidenceLevel | None = None
    observation_period_start: date | None = None
    observation_period_end: date | None = None
    formula_version: str | None = Field(default="campaign-planner-v2.0", min_length=1, max_length=64)

    @model_validator(mode="before")
    @classmethod
    def normalize_scenario_bounds(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        copied = dict(data)
        kind = copied.get("kind")
        cons = copied.get("conservative_value")
        opt = copied.get("optimistic_value")
        if copied.get("lower_bound") is None and copied.get("upper_bound") is None and cons is not None and opt is not None:
            if kind in {"ctr", "conversation_rate", "daily_budget"}:
                copied["lower_bound"] = cons
                copied["upper_bound"] = opt
            else:
                copied["lower_bound"] = opt
                copied["upper_bound"] = cons
        return copied

    @model_validator(mode="after")
    def validate_via_task11_contract(self) -> BenchmarkCreateRequest:
        if self.lower_bound is None or self.upper_bound is None:
            raise ValueError("Provide either (lower_bound, upper_bound) or (conservative_value, optimistic_value).")
        if self.verified and self.kind == "conversation_rate" and self.conversion_basis is None:
            raise ValueError("A verified conversation rate requires clicks or reach as its denominator.")
        payload = self.model_dump(exclude={"conservative_value", "optimistic_value"})
        MetricBenchmark.model_validate(payload)
        return self


class BenchmarkUpdateRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    geographic_scope: GeographicScope | None = None
    platform: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    media_type: Literal["image", "video", "mixed"] | None = None
    currency: Currency | None = None
    industry: str | None = Field(default=None, max_length=120)
    ad_objective: str | None = Field(default=None, max_length=120)
    publisher_platform: str | None = Field(default=None, max_length=64)
    budget_basis: Literal["per_ad_day", "shared_campaign_day"] | None = None
    conversion_basis: Literal["clicks", "reach"] | None = None
    rate_unit: Literal["fraction", "percent"] | None = None
    lower_bound: MetricAmount | None = None
    upper_bound: MetricAmount | None = None
    conservative_value: MetricAmount | None = None
    optimistic_value: MetricAmount | None = None
    base_value: MetricAmount | None = None
    valid_from: AwareDatetime | None = None
    valid_until: AwareDatetime | None = None
    source_reference: str | None = Field(default=None, min_length=1, max_length=500)
    methodology: str | None = Field(default=None, min_length=1, max_length=2000)
    benchmark_version: str | None = Field(default=None, min_length=1, max_length=64)
    configuration_version: str | None = Field(default=None, min_length=1, max_length=64)
    verified: bool | None = None
    data_source_type: BenchmarkDataSourceType | None = None
    sample_size: int | None = Field(default=None, ge=1)
    confidence_level: BenchmarkConfidenceLevel | None = None
    observation_period_start: date | None = None
    observation_period_end: date | None = None
    formula_version: str | None = Field(default=None, min_length=1, max_length=64)


class BenchmarkRevokeRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=3, max_length=500)


class BenchmarkSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    benchmark_id: UUID
    kind: BenchmarkKind
    geographic_scope: str
    platform: str
    media_type: str | None = None
    currency: str | None = None
    industry: str | None = None
    ad_objective: str | None = None
    publisher_platform: str | None = None
    budget_basis: Literal["per_ad_day", "shared_campaign_day"] | None = None
    conversion_basis: Literal["clicks", "reach"] | None = None
    rate_unit: Literal["fraction", "percent"]
    lower_bound: Decimal
    upper_bound: Decimal
    base_value: Decimal | None = None
    conservative_value: Decimal | None = None
    effective_base_value: Decimal | None = None
    optimistic_value: Decimal | None = None
    valid_from: AwareDatetime
    valid_until: AwareDatetime
    source_reference: str
    methodology: str
    benchmark_version: str
    configuration_version: str
    verified: bool
    is_revoked: bool
    revoked_at: AwareDatetime | None = None
    revoked_reason: str | None = None
    data_source_type: BenchmarkDataSourceType = "ADMIN_CONFIGURED"
    sample_size: int | None = None
    confidence_level: BenchmarkConfidenceLevel | None = None
    observation_period_start: date | None = None
    observation_period_end: date | None = None
    formula_version: str = "campaign-planner-v2.0"
    updated_at: AwareDatetime


class BenchmarkMutationResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    benchmark: BenchmarkSummary
    estimates_invalidated: int = Field(ge=0)
    analytics_invalidated: int = Field(ge=0)


class AdminPolicyConfigRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    freshness_threshold_seconds: int = Field(default=86400, ge=60, le=2_592_000)
    collector_batch_size: int = Field(default=100, ge=1, le=500)
    collector_max_pages_per_job: int = Field(default=1, ge=1, le=5)
    collector_max_concurrent_jobs: int = Field(default=2, ge=1, le=16)
    history_retention_days: int = Field(default=90, ge=1, le=3650)
    retention_batch_size: int = Field(default=200, ge=1, le=500)
    allow_live_refresh_for_paid_tiers: bool = False
    discovery_feed_page_size: int = Field(default=20, ge=5, le=50)
    discovery_prioritize_active: bool = True
    discovery_prioritize_media: bool = True
    discovery_prioritize_recent: bool = True
    discovery_prioritize_scored: bool = True
    discovery_diversity_enabled: bool = True
    effective_from: AwareDatetime | None = None
    notes: str | None = Field(default=None, max_length=500)


class AdminPolicyConfigSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    policy_key: str
    freshness_threshold_seconds: int
    collector_batch_size: int
    collector_max_pages_per_job: int
    collector_max_concurrent_jobs: int
    history_retention_days: int
    retention_batch_size: int
    allow_live_refresh_for_paid_tiers: bool
    discovery_feed_page_size: int = 20
    discovery_prioritize_active: bool = True
    discovery_prioritize_media: bool = True
    discovery_prioritize_recent: bool = True
    discovery_prioritize_scored: bool = True
    discovery_diversity_enabled: bool = True
    effective_from: AwareDatetime
    notes: str | None = None
    updated_at: AwareDatetime


class AdminUserSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: UUID
    tenant_id: UUID
    tenant_name: str
    email: str
    full_name: str
    role: Literal["customer", "admin"]
    status: str
    active_plan_code: str | None = None
    last_login_at: AwareDatetime | None = None
    created_at: AwareDatetime


class AdminUserStatusUpdate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["active", "suspended"]
    reason: str = Field(min_length=2, max_length=300)


class AdminAssignPlanRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    plan_code: str = Field(min_length=2, max_length=64)
    duration_days: int | None = Field(default=None, ge=1, le=3650)
    reason: str = Field(min_length=2, max_length=300)


class AdminPaymentSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    transaction_id: UUID
    order_code: str
    tenant_id: UUID
    tenant_name: str
    plan_code: str
    provider: str
    amount_expected: Decimal
    amount_paid: Decimal | None = None
    currency: str
    status: str
    external_reference: str | None = None
    paid_at: AwareDatetime | None = None
    created_at: AwareDatetime


class AdminWebhookSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    webhook_id: UUID
    provider: str
    external_event_id: str
    order_code: str | None = None
    processing_status: str
    amount_received: Decimal | None = None
    error_reason: str | None = None
    received_at: AwareDatetime


class AdminCollectorJobSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    job_id: UUID
    provider: str
    operation: str
    status: str
    records_received: int
    records_inserted: int
    records_updated: int
    records_skipped: int
    error_code: str | None = None
    started_at: AwareDatetime
    completed_at: AwareDatetime | None = None


class AdminAuditLogEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    audit_id: UUID
    actor_user_id: UUID | None = None
    actor_email: str
    action: str
    target_type: str
    target_id: str
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    effective_at: AwareDatetime
    created_at: AwareDatetime


class SharedWarehouseStats(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_unique_ads: int = Field(default=0, ge=0)
    total_fanpages_collected: int = Field(default=0, ge=0)
    new_ads_today: int = Field(default=0, ge=0)
    active_ads_count: int = Field(default=0, ge=0)
    ads_with_image_count: int = Field(default=0, ge=0)
    ads_with_video_count: int = Field(default=0, ge=0)
    discovery_feed_serves_today: int = Field(default=0, ge=0)
    discovery_feed_serves_total: int = Field(default=0, ge=0)
    local_cache_requests_today: int = Field(default=0, ge=0)
    local_cache_requests_total: int = Field(default=0, ge=0)
    gateway_requests_today: int = Field(default=0, ge=0)
    gateway_requests_total: int = Field(default=0, ge=0)


class AdminOverviewStats(BaseModel):
    model_config = ConfigDict(frozen=True)

    generated_at: datetime
    total_users: int = Field(ge=0)
    total_tenants: int = Field(ge=0)
    active_subscriptions: int = Field(ge=0)
    paid_revenue_total: Decimal
    customer_operations_today: dict[str, int]
    upstream_requests_today: int = Field(ge=0)
    ai_requests_today: int = Field(ge=0)
    media_download_stats: MediaDownloadUsageStats
    shared_warehouse: SharedWarehouseStats = Field(
        default_factory=SharedWarehouseStats
    )
    quota_separation_note: str = (
        "Customer subscription usage is tracked independently from real upstream gateway "
        "requests, AI vision requests, and client CDN media download completions."
    )
