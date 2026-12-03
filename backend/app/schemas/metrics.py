"""Provider-neutral metric evidence; query country is never measurement scope."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

SPEND_FORMULA_VERSION = "spend-cpm-v1.0"
REACH_FORMULA_VERSION = "reach-frequency-v1.0"

MetricName = Literal[
    "spend", "impressions", "reach", "eu_total_reach", "estimated_audience_size",
    "frequency", "cpm", "ctr", "clicks", "conversations", "conversation_rate",
    "cpc", "cost_per_conversation",
]
SourceClassification = Literal["SOURCE_REPORTED", "SOURCE_ESTIMATED"]
MetricClassification = Literal[
    "SOURCE_REPORTED", "SOURCE_ESTIMATED", "TOOLNET_ESTIMATED", "INSUFFICIENT_DATA"
]
MetricAmount = Annotated[
    Decimal, Field(ge=0, max_digits=24, decimal_places=6, allow_inf_nan=False)
]
MetricCount = Annotated[int, Field(ge=0, le=999_999_999_999_999_999, strict=True)]
GeographicScope = Annotated[
    str, Field(pattern=r"^(?:country:[A-Z]{2}|region:[A-Z0-9_-]{2,32}|global|unknown)$")
]
ProviderName = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class MetricScope(BaseModel):
    """Exact, explicitly supplied measurement geography, platform, and period."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    geographic_scope: GeographicScope = "unknown"
    platform: str = Field(default="meta", pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    media_type: Literal["image", "video", "mixed"] | None = None
    period_start: date | None = None
    period_end: date | None = None
    industry: str | None = Field(default=None, min_length=1, max_length=120)
    ad_objective: str | None = Field(default=None, min_length=1, max_length=120)

    @model_validator(mode="after")
    def validate_period(self) -> MetricScope:
        if (self.period_start is None) != (self.period_end is None):
            raise ValueError("Measurement period must have both dates or neither.")
        if self.period_start is not None and self.period_end is not None and self.period_end < self.period_start:
            raise ValueError("Measurement period ends before it starts.")
        return self

    @property
    def is_comparable(self) -> bool:
        return self.geographic_scope != "unknown" and self.period_start is not None

    @property
    def key(self) -> str:
        payload = self.model_dump(mode="json")
        # Preserve identities of TASK 11 evidence already stored before segmentation.
        for name in ("industry", "ad_objective"):
            if payload[name] is None:
                payload.pop(name)
        return metric_fingerprint(payload)


class MetricComparisonContext(BaseModel):
    """One provider and exact scope; money comparisons require explicit currency."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_provider: ProviderName
    metric_scope: MetricScope
    currency: Currency | None = None
    metric_classification: Literal["TOOLNET_ESTIMATED"] = "TOOLNET_ESTIMATED"
    comparison_basis: Literal["lower_bound"] = "lower_bound"

    @model_validator(mode="after")
    def require_comparable_scope(self) -> MetricComparisonContext:
        if not self.metric_scope.is_comparable:
            raise ValueError("Comparison requires explicit geography and measurement dates.")
        return self


class AudienceSizeRange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    lower: MetricCount | None = None
    upper: MetricCount | None = None

    @model_validator(mode="after")
    def validate_range(self) -> AudienceSizeRange:
        if self.lower is not None and self.upper is not None and self.upper < self.lower:
            raise ValueError("Audience range is reversed.")
        return self


class AdMetricEvidence(BaseModel):
    """Canonical source contract. Null/open bounds are preserved, never filled with 0."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    spend_min: MetricAmount | None = None
    spend_max: MetricAmount | None = None
    currency: Currency | None = None
    impressions_min: MetricCount | None = None
    impressions_max: MetricCount | None = None
    reach_min: MetricCount | None = None
    reach_max: MetricCount | None = None
    clicks_min: MetricCount | None = None
    clicks_max: MetricCount | None = None
    conversations_min: MetricCount | None = None
    conversations_max: MetricCount | None = None
    frequency_min: MetricAmount | None = None
    frequency_max: MetricAmount | None = None
    cpm_min: MetricAmount | None = None
    cpm_max: MetricAmount | None = None
    ctr_min: MetricAmount | None = None
    ctr_max: MetricAmount | None = None
    conversion_basis: Literal["clicks", "reach"] | None = None
    conversation_rate_min: MetricAmount | None = None
    conversation_rate_max: MetricAmount | None = None
    cpc_min: MetricAmount | None = None
    cpc_max: MetricAmount | None = None
    cost_per_conversation_min: MetricAmount | None = None
    cost_per_conversation_max: MetricAmount | None = None
    rate_unit: Literal["fraction", "percent"] = "fraction"
    eu_total_reach: MetricCount | None = None
    estimated_audience_size: AudienceSizeRange | MetricCount | None = None
    metric_scope: MetricScope = Field(default_factory=MetricScope)
    source_provider: ProviderName
    observed_at: AwareDatetime
    source_updated_at: AwareDatetime | None = None
    evidence_reference: str = Field(min_length=1, max_length=500)
    spend_classification: SourceClassification = "SOURCE_REPORTED"
    impressions_classification: SourceClassification = "SOURCE_REPORTED"
    reach_classification: SourceClassification = "SOURCE_REPORTED"
    performance_classification: SourceClassification = "SOURCE_REPORTED"
    data_quality: Literal["verified", "partial", "unverified"] = "unverified"

    @field_validator("observed_at", "source_updated_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None

    @model_validator(mode="after")
    def validate_evidence(self) -> AdMetricEvidence:
        for metric in ("spend", "impressions", "reach", "clicks", "conversations", "frequency", "cpm", "ctr", "conversation_rate", "cpc", "cost_per_conversation"):
            lower, upper = getattr(self, f"{metric}_min"), getattr(self, f"{metric}_max")
            if lower is not None and upper is not None and upper < lower:
                raise ValueError(f"{metric} range is reversed.")
        if any(getattr(self, f"{name}_{bound}") is not None for name in ("spend", "cpm", "cpc", "cost_per_conversation") for bound in ("min", "max")) and self.currency is None:
            raise ValueError("Source spend requires a currency.")
        for name in ("ctr", "conversation_rate"):
            if any(value is not None and value > (100 if self.rate_unit == "percent" else 1)
                   for value in (getattr(self, f"{name}_min"), getattr(self, f"{name}_max"))):
                raise ValueError("Source rates must match their explicit fraction/percent unit.")
        if any(value is not None and value < 1 for value in (self.frequency_min, self.frequency_max)):
            raise ValueError("Frequency must be at least one.")
        if self.source_updated_at is not None and self.source_updated_at > self.observed_at:
            raise ValueError("Source update cannot occur after the source observation.")
        if self.reach_min is not None and self.impressions_max is not None and self.reach_min > self.impressions_max:
            raise ValueError("Reach cannot exceed impressions in the same scope/period.")
        if self.reach_max is not None and self.impressions_max is not None and self.reach_max > self.impressions_max:
            raise ValueError("Reach cannot exceed impressions in the same scope/period.")
        return self


class SourceMetric(BaseModel):
    """One source metric with its own scope, classification, evidence and unit."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_name: MetricName
    conversion_basis: Literal["clicks", "reach"] | None = None
    lower_bound: MetricAmount | None
    upper_bound: MetricAmount | None
    currency: Currency | None = None
    unit: Literal["currency", "impressions", "people", "potential_people", "ratio", "fraction", "clicks", "conversations"]
    metric_scope: MetricScope
    metric_classification: SourceClassification
    source_provider: ProviderName
    observed_at: AwareDatetime
    source_updated_at: AwareDatetime | None = None
    evidence_reference: str = Field(min_length=1, max_length=500)
    data_quality: Literal["verified", "partial", "unverified"]
    limitations: tuple[str, ...] = ()

    @field_validator("observed_at", "source_updated_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None

    @model_validator(mode="after")
    def validate_metric(self) -> SourceMetric:
        if self.lower_bound is not None and self.upper_bound is not None and self.upper_bound < self.lower_bound:
            raise ValueError("Source metric range is reversed.")
        if self.metric_name == "eu_total_reach" and self.metric_scope.geographic_scope != "region:EU":
            raise ValueError("eu_total_reach must remain EU-scoped.")
        if self.metric_name in {"spend", "cpm", "cpc", "cost_per_conversation"} and self.currency is None:
            raise ValueError("Spend requires currency.")
        expected_units = {
            "spend":"currency", "cpm":"currency", "cpc":"currency", "cost_per_conversation":"currency",
            "impressions":"impressions", "reach":"people", "eu_total_reach":"people",
            "estimated_audience_size":"potential_people", "clicks":"clicks", "conversations":"conversations",
            "frequency":"ratio", "ctr":"fraction", "conversation_rate":"fraction",
        }
        if self.unit != expected_units[self.metric_name]:
            raise ValueError("Source metric unit is incompatible with its name.")
        if self.unit != "currency" and self.currency is not None:
            raise ValueError("Non-monetary source metrics cannot carry a currency.")
        if self.metric_name in {"impressions", "reach", "eu_total_reach", "estimated_audience_size", "clicks", "conversations"} and any(
            value is not None and value != value.to_integral_value()
            for value in (self.lower_bound, self.upper_bound)
        ):
            raise ValueError("Source impression/audience/reach counts must be integers.")
        if self.metric_name in {"ctr", "conversation_rate"} and (self.unit != "fraction" or any(
            value is not None and value > 1 for value in (self.lower_bound, self.upper_bound)
        )):
            raise ValueError("Canonical source rates must be fractions between zero and one.")
        if self.metric_name == "frequency" and any(value is not None and value < 1 for value in (self.lower_bound, self.upper_bound)):
            raise ValueError("Frequency must be at least one.")
        return self

    @property
    def fingerprint(self) -> str:
        payload = self.model_dump(mode="json")
        if self.conversion_basis is None:
            payload.pop("conversion_basis", None)
        for field_name in ("status", "reason_codes"):
            payload.pop(field_name, None)
        for name in ("industry", "ad_objective"):
            if payload["metric_scope"][name] is None:
                payload["metric_scope"].pop(name)
        return metric_fingerprint(payload)


def metric_fingerprint(payload: object) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
