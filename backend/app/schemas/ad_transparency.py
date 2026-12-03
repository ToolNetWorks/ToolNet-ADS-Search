"""Optional source transparency facts; targeting and delivered reach stay separate."""

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.utils.metric_ranges import (
    parse_count_range,
    parse_duration_seconds,
    parse_money_range,
)


class AdTransparency(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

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
    age_country_gender_reach_breakdown: list[dict[str, Any]] | None = None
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

    @model_validator(mode="before")
    @classmethod
    def map_provider_metric_fields(cls, value: Any) -> Any:
        """Accept ADS API display fields without silently dropping them."""

        if not isinstance(value, dict):
            return value
        payload = dict(value)
        if payload.get("spend_min") is None and payload.get("spend_max") is None:
            parsed_spend = parse_money_range(
                payload.get("spend"), payload.get("currency")
            )
            if parsed_spend is not None:
                lower, upper, currency = parsed_spend
                payload["spend_min"] = lower
                payload["spend_max"] = upper
                payload["currency"] = payload.get("currency") or currency
        if payload.get("total_reach") is None:
            parsed_reach = parse_count_range(payload.get("reach_estimate"))
            if parsed_reach is not None:
                payload["total_reach"] = parsed_reach[1] or parsed_reach[0]
        if (
            payload.get("estimated_audience_size_min") is None
            and payload.get("estimated_audience_size_max") is None
        ):
            parsed_audience = parse_count_range(payload.get("estimated_audience_size"))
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
