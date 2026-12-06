"""Optional source transparency facts; targeting and delivered reach stay separate."""

from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.utils.metric_ranges import (
    parse_count_range,
    parse_duration_seconds,
    parse_money_range,
)


class MetricRange(BaseModel):
    """A source-provided lower/upper range; missing bounds remain unknown."""

    model_config = ConfigDict(extra="allow", strict=True)

    lower: int | None = Field(default=None, ge=0)
    upper: int | None = Field(default=None, ge=0)


def reported_reach_field(scope: object) -> str | None:
    if not isinstance(scope, str):
        return None
    return {
        "EU": "eu_total_reach", "region:EU": "eu_total_reach",
        "UK": "uk_total_reach", "GB": "uk_total_reach", "region:UK": "uk_total_reach", "country:GB": "uk_total_reach",
        "VN": "vn_total_reach", "country:VN": "vn_total_reach", "global": "global_reach", "GLOBAL": "global_reach",
    }.get(scope)


def reported_location(row: dict[str, Any]) -> object:
    return row.get("scope") or row.get("location") or row.get("key") or row.get("country")


def _map_scoped_reach(payload: dict[str, Any]) -> None:
    """Promote only explicitly labelled delivery totals, preserving field ownership."""
    owners = dict(payload.get("field_sources") or {})
    provenance = dict(payload.get("field_provenance") or {})
    info = provenance.get("total_reach") or {}
    scope = info.get("metric_scope") if isinstance(info, dict) else None
    totals = [(reported_reach_field(scope), payload.get("total_reach"), "total_reach")]
    for key in ("total_reach_by_location", "regional_audience"):
        rows = payload.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict):
                totals.append((reported_reach_field(reported_location(row)),
                               row.get("total_reach", row.get("reach", row.get("value"))), key))
    for target in {name for name, _, _ in totals if name is not None}:
        if payload.get(target) is not None:
            continue
        amounts = [(amount, key) for name, amount, key in totals if name == target and type(amount) is int and amount >= 0]
        if len({amount for amount, _ in amounts}) != 1:
            continue
        amount, field = amounts[0]
        payload[target] = amount
        owner = owners.get(field) or payload.get("provider")
        if owner:
            owners[target] = owner
            payload["field_sources"] = owners
        if field in provenance:
            provenance[target] = provenance[field]
            payload["field_provenance"] = provenance


class AdTransparency(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    # Normalized unified-ad-v2 facts stored in the existing observation JSON.
    page_likes: int | None = Field(default=None, ge=0)
    page_categories: list[str] | None = None
    domain: str | None = None
    country: str | None = None
    countries: list[str] | None = None
    languages: list[str] | None = None
    creation_time: str | None = None
    display_format: str | None = None
    categories: list[str] | None = None
    gated_type: str | None = None
    ad_library_url: str | None = None
    snapshot_url: str | None = None
    images: list[str] | None = None
    videos: list[str] | None = None
    thumbnails: list[str] | None = None
    creative_count: int | None = Field(default=None, ge=0)
    creative_bodies: list[str] | None = None
    creative_titles: list[str] | None = None
    creative_descriptions: list[str] | None = None
    creative_captions: list[str] | None = None
    extra_texts: list[str] | None = None
    extra_links: list[str] | None = None
    collation_id: str | None = None
    target_countries: list[str] | None = None
    included_locations: list[dict[str, Any]] | None = None
    target_regions: list[dict[str, Any] | str] | None = None
    vn_total_reach: int | None = Field(default=None, ge=0)
    uk_total_reach: int | None = Field(default=None, ge=0)
    delivery_by_region: list[dict[str, Any]] | None = None
    demographic_distribution: list[dict[str, Any]] | None = None
    beneficiary: str | None = None
    beneficiaries: list[str] | None = None
    payer: str | None = None
    payers: list[str] | None = None
    branded_content: dict[str, Any] | None = None
    regional_regulation_data: dict[str, Any] | None = None
    spend: MetricRange | str | None = None
    estimated_audience_size: MetricRange | int | str | None = None
    spend_text: str | None = None
    impressions_text: str | None = None
    estimated_audience_size_text: str | None = None
    frequency: float | MetricRange | None = None
    clicks: int | MetricRange | None = None
    ctr: float | None = None
    cpm: float | None = None
    cpc: float | None = None
    engagement: dict[str, Any] | None = None
    video_views: int | None = None
    field_provenance: dict[str, dict[str, Any]] = Field(default_factory=dict)
    field_status: dict[str, str] = Field(default_factory=dict)
    data_sources: list[str] = Field(default_factory=list)
    media_sources: dict[str, str] = Field(default_factory=dict)
    data_completeness: dict[str, Any] | None = None
    missing_fields: list[str] = Field(default_factory=list)
    enrichment_status: str | None = None
    page_avatar_url: str | None = None
    cta_type: str | None = None
    active_duration_seconds: int | None = Field(default=None, ge=0)
    ad_variant_count: int | None = Field(default=None, ge=0)
    spend_min: Decimal | None = Field(default=None, ge=0)
    spend_max: Decimal | None = Field(default=None, ge=0)
    currency: str | None = None
    total_reach: int | None = Field(default=None, ge=0)
    estimated_audience_size_min: int | None = Field(default=None, ge=0)
    estimated_audience_size_max: int | None = Field(default=None, ge=0)
    collation_count: int | None = Field(default=None, ge=0)
    historical_snapshots: list[dict[str, Any]] | None = Field(
        default=None, max_length=500
    )
    has_multiple_versions: bool | None = None
    creative_variants: list[dict[str, Any]] | None = Field(default=None, max_length=500)
    grouped_ad_ids: list[str] | None = Field(default=None, max_length=500)
    target_ages: list[str] | None = None
    target_age_min: int | None = Field(default=None, ge=0, le=130)
    target_age_max: int | str | None = None
    target_gender: str | None = None
    target_locations: list[dict[str, Any] | str] | None = None
    excluded_locations: list[dict[str, Any] | str] | None = None
    eu_total_reach: int | None = Field(default=None, ge=0)
    global_reach: int | None = Field(default=None, ge=0)
    total_reach_by_location: list[dict[str, Any]] | None = None
    age_country_gender_reach_breakdown: list[dict[str, Any]] | dict[str, Any] | None = None
    eu_demographic_breakdown: list[dict[str, Any]] | None = None
    eu_country_breakdown: list[dict[str, Any]] | None = None
    audience_delivery_scope: str | None = None
    regional_audience: list[dict[str, Any]] | None = None
    reach_by_country: list[dict[str, Any]] | dict[str, Any] | None = None
    reach_by_age: list[dict[str, Any]] | dict[str, Any] | None = None
    reach_by_gender: list[dict[str, Any]] | dict[str, Any] | None = None
    beneficiary_payers: list[dict[str, Any]] | dict[str, Any] | None = None
    advertiser_information: dict[str, Any] | None = None
    eu_transparency: bool | dict[str, Any] | None = None
    paid_for_by: str | None = None
    observed_at: str | None = None
    field_sources: dict[str, str] = Field(default_factory=dict)
    impressions_min: int | None = Field(default=None, ge=0)
    impressions_max: int | None = Field(default=None, ge=0)
    budget: int | None = Field(default=None, ge=0)
    daily_budget: int | None = Field(default=None, ge=0)
    lifetime_budget: int | None = Field(default=None, ge=0)
    budget_currency: str | None = None
    current_week_spend: int | None = Field(default=None, ge=0)
    spend_scope: str | None = None
    measurement_period: str | None = None
    reaction_count: int | None = Field(default=None, ge=0)
    ad_delivery_start_time: str | None = None
    ad_delivery_stop_time: str | None = None
    paid_impressions: int | None = Field(default=None, ge=0)
    vn_reach: int | None = Field(default=None, ge=0)

    @model_validator(mode="before")
    @classmethod
    def map_provider_metric_fields(cls, value: Any) -> Any:
        """Accept ADS API display fields without silently dropping them."""

        if not isinstance(value, dict):
            return value
        payload = dict(value)
        _map_scoped_reach(payload)
        if payload.get("spend_min") is None and payload.get("spend_max") is None:
            parsed_spend = parse_money_range(
                payload.get("spend") if payload.get("spend") is not None else payload.get("spend_text"),
                payload.get("currency")
            )
            if parsed_spend is not None:
                lower, upper, currency = parsed_spend
                payload["spend_min"] = lower
                payload["spend_max"] = upper
                payload["currency"] = payload.get("currency") or currency
        if (
            payload.get("estimated_audience_size_min") is None
            and payload.get("estimated_audience_size_max") is None
        ):
            audience = payload.get("estimated_audience_size")
            parsed_audience = parse_count_range(payload.get("reach_estimate") if audience is None else audience)
            if parsed_audience is not None:
                payload["estimated_audience_size_min"] = parsed_audience[0]
                payload["estimated_audience_size_max"] = parsed_audience[1]
        if payload.get("active_duration_seconds") is None:
            parsed_duration = parse_duration_seconds(payload.get("total_active_time"))
            if parsed_duration is not None:
                payload["active_duration_seconds"] = parsed_duration
        if payload.get("collation_count") is None:
            parsed_collation = parse_count_range(payload.get("collation_count"))
            if parsed_collation is not None:
                payload["collation_count"] = parsed_collation[1] or parsed_collation[0]
        return payload

    @field_validator("spend_min", "spend_max", mode="before")
    @classmethod
    def read_stored_decimal(cls, value: Any) -> Any:
        if isinstance(value, str):
            try:
                return Decimal(value)
            except InvalidOperation as exc:
                raise ValueError("Invalid spend amount.") from exc
        return value

    @field_validator("currency", mode="before")
    @classmethod
    def normalize_currency(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        candidate = value.strip().upper()
        return candidate if len(candidate) == 3 and candidate.isalpha() else None

    @model_validator(mode="after")
    def validate_metric_ranges(self) -> "AdTransparency":
        if (
            self.spend_min is not None
            and self.spend_max is not None
            and self.spend_max < self.spend_min
        ):
            raise ValueError("Spend range is reversed.")
        if (
            self.estimated_audience_size_min is not None
            and self.estimated_audience_size_max is not None
            and self.estimated_audience_size_max < self.estimated_audience_size_min
        ):
            raise ValueError("Estimated audience range is reversed.")
        return self


TRANSPARENCY_FIELDS = frozenset(AdTransparency.model_fields)
