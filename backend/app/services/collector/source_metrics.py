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


def _media_type(ad: NormalizedAd) -> Literal["image", "video", "mixed"] | None:
    media_types = {item.type for item in ad.media}
    if media_types == {"image", "video"}:
        return "mixed"
    return next(iter(media_types), None)


def _period(
    start_date: date | None, end_date: date | None, observed_at: datetime
) -> tuple[date, date]:
    if start_date is not None and end_date is not None and end_date >= start_date:
        return start_date, end_date
    if start_date is not None and start_date <= observed_at.date():
        return start_date, observed_at.date()
    return observed_at.date(), observed_at.date()


def build_source_metric_evidence(
    ad: NormalizedAd,
    *,
    platform: str,
    country_code: str | None,
    start_date: date | None,
    end_date: date | None,
    observed_at: datetime,
) -> AdMetricEvidence | None:
    """Build one evidence bundle from fields already present on the ad.

    Missing fields stay missing.  Parsed display ranges are marked ``partial``
    so the estimator can use them with lower confidence while keeping the
    original source reference.
    """

    if not country_code or len(country_code) != 2 or not country_code.isalpha():
        return None
    period_start, period_end = _period(start_date, end_date, observed_at)
    scope = MetricScope(geographic_scope=f"country:{country_code.upper()}", platform=platform,
                        media_type=_media_type(ad), period_start=period_start, period_end=period_end)
    if not scope.is_comparable:
        return None
    # In v2 the request market is not evidence that delivery was measured there.
    def scoped(field: str) -> bool:
        if not ad.field_provenance:
            return True
        return ad.field_provenance.get(field, {}).get("metric_scope") in (country_code, scope.geographic_scope)

    impressions = ad.impressions if scoped("impressions") else None
    reach = ad.total_reach if scoped("total_reach") else None
    spend_min = ad.spend_min if ad.currency and scoped("spend") else None
    spend_max = ad.spend_max if ad.currency and scoped("spend") else None
    cpm = Decimal(str(ad.cpm)) if ad.cpm is not None and ad.currency and scoped("cpm") else None
    cpc = Decimal(str(ad.cpc)) if ad.cpc is not None and ad.currency and scoped("cpc") else None
    ctr = _reported_ctr(ad, scope)
    clicks = ad.clicks if scoped("clicks") else None
    frequency = ad.frequency if scoped("frequency") else None
    audience = None
    if scoped("estimated_audience_size") and (ad.estimated_audience_size_min is not None or ad.estimated_audience_size_max is not None):
        audience = AudienceSizeRange(lower=ad.estimated_audience_size_min, upper=ad.estimated_audience_size_max)
    low = frequency.lower if isinstance(frequency, MetricRange) else frequency
    high = frequency.upper if isinstance(frequency, MetricRange) else frequency
    if all(v is None for v in (impressions, reach, spend_min, spend_max, audience, clicks, frequency, cpm, cpc, ctr)):
        return None
    return _validated_source_metrics(
        spend_min=spend_min, spend_max=spend_max, currency=ad.currency,
        impressions_min=impressions.lower if impressions else None, impressions_max=impressions.upper if impressions else None,
        reach_min=reach, reach_max=reach, estimated_audience_size=audience,
        ctr_min=ctr, ctr_max=ctr, rate_unit="fraction",
        cpm_min=cpm, cpm_max=cpm, cpc_min=cpc, cpc_max=cpc,
        clicks_min=clicks.lower if isinstance(clicks, MetricRange) else clicks,
        clicks_max=clicks.upper if isinstance(clicks, MetricRange) else clicks,
        frequency_min=Decimal(str(low)) if low is not None and low >= 1 else None,
        frequency_max=Decimal(str(high)) if high is not None and high >= 1 else None,
        metric_scope=scope, source_provider=ad.provider, observed_at=observed_at, source_updated_at=observed_at,
        evidence_reference=f"gateway:{ad.provider}:{ad.library_id}:source_metrics",
        spend_classification="SOURCE_ESTIMATED", impressions_classification="SOURCE_ESTIMATED",
        reach_classification="SOURCE_ESTIMATED", performance_classification="SOURCE_ESTIMATED", data_quality="partial",
    )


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
