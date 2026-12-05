"""Map available ADS API metric fields into canonical source evidence."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import ValidationError

from backend.app.core.logging import get_logger
from backend.app.schemas.ads import MetricRange, NormalizedAd
from backend.app.schemas.metrics import (
    AdMetricEvidence,
    AudienceSizeRange,
    MetricScope,
)

logger = get_logger(__name__)


def _validated_source_metrics(**values: Any) -> AdMetricEvidence | None:
    try:
        return AdMetricEvidence.model_validate(values)
    except ValidationError as exc:
        logger.warning("invalid_source_metric_evidence", invalid_fields=[error["loc"] for error in exc.errors(include_input=False)])
        return None


def _reported_ctr(ad: NormalizedAd, scope: MetricScope) -> Decimal | None:
    if ad.ctr is None:
        return None
    provenance = ad.field_provenance.get("ctr", {})
    if provenance.get("metric_scope") not in (scope.geographic_scope, scope.geographic_scope.removeprefix("country:")):
        return None
    unit = provenance.get("rate_unit") or provenance.get("unit")
    if unit not in ("percent", "fraction"):
        return None
    value = Decimal(str(ad.ctr))
    divisor = Decimal(100) if unit == "percent" else Decimal(1)
    if not value.is_finite() or not 0 <= value <= divisor:
        return None
    return (value / divisor).quantize(Decimal("0.000001"))


def metric_media_type(ad: NormalizedAd) -> Literal["image", "video", "mixed"] | None:
    media_types = {item.type for item in ad.media}
    if media_types == {"image", "video"}:
        return "mixed"
    return next(iter(media_types), None)


def source_metric_bundles(
    ad: NormalizedAd, *, platform: str, observed_at: datetime,
) -> list[AdMetricEvidence]:
    """Keep measurements together only when the source, geography and dates agree."""
    groups: dict[tuple[str, MetricScope, datetime], dict[str, Any]] = {}
    for field in ("spend", "impressions", "total_reach", "frequency", "cpm", "cpc",
                  "clicks", "ctr", "estimated_audience_size"):
        lower: Decimal | float | int | None
        upper: Decimal | float | int | None
        value = getattr(ad, field)
        if field == "spend":
            lower, upper = ad.spend_min, ad.spend_max
        elif field == "estimated_audience_size":
            lower, upper = ad.estimated_audience_size_min, ad.estimated_audience_size_max
        elif isinstance(value, MetricRange):
            lower, upper = value.lower, value.upper
        else:
            lower = upper = value
        if lower is None and upper is None:
            continue
        owner = ad.field_sources.get(field, ad.field_sources.get(f"{field}_min", ad.provider))
        info = ad.field_provenance.get(field, ad.field_provenance.get(f"{field}_min", {}))
        geography = info.get("metric_scope")
        if isinstance(geography, str) and len(geography) == 2 and geography.isalpha():
            geography = f"country:{geography.upper()}"
        try:
            scope = MetricScope(geographic_scope=geography or "unknown", platform=platform,
                                media_type=metric_media_type(ad), period_start=info.get("period_start"),
                                period_end=info.get("period_end"))
            stamp = datetime.fromisoformat(str(info["observed_at"])) if info.get("observed_at") else observed_at
        except (ValueError, TypeError):
            continue
        if stamp.tzinfo is None or (scope.period_end and scope.period_end > stamp.date()):
            continue
        if field in {"spend", "cpm", "cpc"} and (
            not ad.currency or ad.field_sources.get("currency", ad.provider) != owner
            or any(ad.field_sources.get(k, owner) != owner for k in (f"{field}_min", f"{field}_max"))
        ):
            continue
        if field == "ctr":
            lower = upper = _reported_ctr(ad, scope)
            if lower is None:
                continue
        if field == "frequency" and any(v is not None and v < 1 for v in (lower, upper)):
            continue
        group = groups.setdefault((owner, scope, stamp), {})
        if field in {"spend", "cpm", "cpc"}:
            group["currency"] = ad.currency
        if field == "estimated_audience_size":
            group[field] = AudienceSizeRange(lower=ad.estimated_audience_size_min, upper=ad.estimated_audience_size_max)
            continue
        name = "reach" if field == "total_reach" else field
        group[f"{name}_min"], group[f"{name}_max"] = lower, upper

    records = []
    for (owner, scope, stamp), values in groups.items():
        bundle = _validated_source_metrics(
            **values, metric_scope=scope, source_provider=owner,
            observed_at=stamp, source_updated_at=stamp,
            evidence_reference=f"source:{owner}:{ad.library_id}:metrics",
            spend_classification="SOURCE_ESTIMATED", impressions_classification="SOURCE_ESTIMATED",
            reach_classification="SOURCE_ESTIMATED", performance_classification="SOURCE_ESTIMATED",
            data_quality="partial",
        )
        if bundle is not None:
            records.append(bundle)
    return records


def build_source_metric_evidence(
    ad: NormalizedAd, *, platform: str, country_code: str | None,
    start_date: date | None, end_date: date | None, observed_at: datetime,
) -> AdMetricEvidence | None:
    """Compatibility for callers requesting a single country measurement bundle."""
    records = [item for item in source_metric_bundles(ad, platform=platform, observed_at=observed_at)
               if item.metric_scope.geographic_scope == f"country:{country_code}"]
    return records[0] if len(records) == 1 else None


def evidence_from_stored_transparency(
    *,
    provider: str,
    library_id: str,
    country_code: str | None,
    platform: str,
    transparency: dict[str, object],
    observed_at: datetime,
    start_date: date | None,
    end_date: date | None,
) -> AdMetricEvidence | None:
    """Backfill evidence from an already stored observation (no provider call)."""

    if not isinstance(transparency, dict) or not transparency:
        return None
    ad = NormalizedAd.model_validate(
        {
            "provider": provider,
            "library_id": library_id,
            "country_code": country_code,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            **transparency,
        }
    )
    return build_source_metric_evidence(
        ad,
        platform=platform,
        country_code=country_code,
        start_date=start_date,
        end_date=end_date,
        observed_at=observed_at,
    )
