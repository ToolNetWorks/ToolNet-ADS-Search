"""Offline normalization; EU reach and potential audience never become VN reach."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.metrics import (
    AdMetricEvidence,
    AudienceSizeRange,
    MetricCount,
    MetricScope,
    SourceMetric,
)


def normalize_metric_evidence(evidence: AdMetricEvidence) -> tuple[SourceMetric, ...]:
    """Split a canonical bundle into individually scoped metrics, without summing."""

    shared = evidence.model_dump(include={
        "metric_scope", "source_provider", "observed_at", "source_updated_at",
        "evidence_reference", "data_quality",
    })
    records: list[SourceMetric] = []
    for name, unit in (
        ("spend", "currency"), ("impressions", "impressions"), ("reach", "people"),
        ("frequency", "ratio"), ("cpm", "currency"), ("ctr", "fraction"), ("clicks", "clicks"),
        ("conversations", "conversations"), ("conversation_rate", "fraction"),
        ("cpc", "currency"), ("cost_per_conversation", "currency"),
    ):
        lower, upper = getattr(evidence, f"{name}_min"), getattr(evidence, f"{name}_max")
        if lower is None and upper is None:
            continue
        if name in {"ctr", "conversation_rate"} and evidence.rate_unit == "percent":
            lower = lower / Decimal(100) if lower is not None else None
            upper = upper / Decimal(100) if upper is not None else None
        records.append(SourceMetric.model_validate({
            **shared, "conversion_basis": evidence.conversion_basis if name == "conversation_rate" else None,
            "metric_name": name, "lower_bound": lower, "upper_bound": upper,
            "currency": evidence.currency if unit == "currency" else None, "unit": unit,
            "metric_classification": getattr(evidence, f"{name}_classification", evidence.performance_classification),
        }))
    if evidence.eu_total_reach is not None:
        eu_shared = {**shared, "metric_scope": evidence.metric_scope.model_copy(update={"geographic_scope": "region:EU"})}
        records.append(SourceMetric.model_validate({
            **eu_shared, "metric_name": "eu_total_reach", "lower_bound": evidence.eu_total_reach,
            "upper_bound": evidence.eu_total_reach, "unit": "people", "metric_classification": "SOURCE_ESTIMATED",
            "limitations": ("EU-only reach; not Vietnam or global reach. Query country does not imply coverage.",),
        }))
    audience = evidence.estimated_audience_size
    if audience is not None:
        lower, upper = (audience.lower, audience.upper) if isinstance(audience, AudienceSizeRange) else (audience, audience)
        records.append(SourceMetric.model_validate({
            **shared, "metric_name": "estimated_audience_size", "lower_bound": lower, "upper_bound": upper,
            "unit": "potential_people", "metric_classification": "SOURCE_ESTIMATED",
            "limitations": ("Potential audience size is not observed reach, impressions, views, or clicks.",),
        }))
    return tuple(records)


class MetaOfficialRange(BaseModel):
    """Numeric strings accepted at this offline wire boundary only."""

    model_config = ConfigDict(extra="forbid")

    lower_bound: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    upper_bound: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)


class MetaOfficialMetricPayload(BaseModel):
    """Compatibility DTO, not a registered/production Meta Official integration."""

    model_config = ConfigDict(extra="ignore")

    spend: MetaOfficialRange | None = None
    currency: str | None = None
    impressions: MetaOfficialRange | None = None
    eu_total_reach: MetricCount | None = None
    estimated_audience_size: MetaOfficialRange | None = None

    def to_evidence(
        self, *, metric_scope: MetricScope, observed_at: datetime,
        evidence_reference: str, source_updated_at: datetime | None = None,
    ) -> AdMetricEvidence:
        def count(value: Decimal | None) -> int | None:
            if value is None:
                return None
            if not value.is_finite() or value != value.to_integral_value():
                raise ValueError("Count bounds must be finite integers.")
            return int(value)

        return AdMetricEvidence(
            spend_min=self.spend.lower_bound if self.spend else None,
            spend_max=self.spend.upper_bound if self.spend else None,
            currency=self.currency,
            impressions_min=count(self.impressions.lower_bound) if self.impressions else None,
            impressions_max=count(self.impressions.upper_bound) if self.impressions else None,
            eu_total_reach=self.eu_total_reach,
            estimated_audience_size=AudienceSizeRange(
                lower=count(self.estimated_audience_size.lower_bound), upper=count(self.estimated_audience_size.upper_bound),
            ) if self.estimated_audience_size else None,
            metric_scope=metric_scope, source_provider="meta_official", observed_at=observed_at,
            source_updated_at=source_updated_at, evidence_reference=evidence_reference,
            spend_classification="SOURCE_ESTIMATED", impressions_classification="SOURCE_ESTIMATED",
            data_quality="unverified",
        )
