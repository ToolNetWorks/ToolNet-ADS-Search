"""Optional source transparency facts; targeting and delivered reach stay separate."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AdTransparency(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    page_avatar_url: str | None = None
    cta_type: str | None = None
    active_duration_seconds: int | None = Field(default=None, ge=0)
    ad_variant_count: int | None = Field(default=None, ge=0)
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


TRANSPARENCY_FIELDS = frozenset(AdTransparency.model_fields)
