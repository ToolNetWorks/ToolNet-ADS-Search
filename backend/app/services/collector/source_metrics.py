"""Map available ADS API metric fields into canonical source evidence."""

from __future__ import annotations

from datetime import date, datetime

from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.metrics import (
    AdMetricEvidence,
    AudienceSizeRange,
    MetricScope,
)


def _media_type(ad: NormalizedAd) -> str | None:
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

    period_start, period_end = _period(start_date, end_date, observed_at)
    
    # Build country-scoped evidence if we have a valid country code
    country_evidence = None
    if country_code and len(country_code) == 2 and country_code.isalpha():
        scope = MetricScope(
            geographic_scope=f"country:{country_code.upper()}",
            platform=platform,
            media_type=_media_type(ad),
            period_start=period_start,
            period_end=period_end,
        )
        if scope.is_comparable:
            impressions_min = ad.impressions.lower if ad.impressions is not None else None
            impressions_max = ad.impressions.upper if ad.impressions is not None else None
            spend_min = ad.spend_min
            spend_max = ad.spend_max
            currency = ad.currency
            if spend_min is not None or spend_max is not None:
                if currency is None:
                    spend_min = spend_max = None
            audience = None
            if (
                ad.estimated_audience_size_min is not None
                or ad.estimated_audience_size_max is not None
            ):
                audience = AudienceSizeRange(
                    lower=ad.estimated_audience_size_min, upper=ad.estimated_audience_size_max
                )
            if any(
                value is not None
                for value in (
                    impressions_min,
                    impressions_max,
                    spend_min,
                    spend_max,
                    ad.total_reach,
                    ad.eu_total_reach,
                    audience,
                )
            ):
                country_evidence = AdMetricEvidence(
                    spend_min=spend_min,
                    spend_max=spend_max,
                    currency=currency if isinstance(currency, str) else None,
                    impressions_min=impressions_min,
                    impressions_max=impressions_max,
                    reach_min=ad.total_reach,
                    reach_max=ad.total_reach,
                    eu_total_reach=None,  # EU reach is separate
                    estimated_audience_size=audience,
                    metric_scope=scope,
                    source_provider=ad.provider,
                    observed_at=observed_at,
                    source_updated_at=observed_at,
                    evidence_reference=f"gateway:{ad.provider}:{ad.library_id}:source_metrics",
                    spend_classification="SOURCE_ESTIMATED",
                    impressions_classification="SOURCE_ESTIMATED",
                    reach_classification="SOURCE_ESTIMATED",
                    performance_classification="SOURCE_ESTIMATED",
                    data_quality="partial",
                )

    # Build EU reach evidence if available (always created, independent of country_code)
    eu_evidence = None
    if ad.eu_total_reach is not None and ad.eu_total_reach > 0:
        eu_scope = MetricScope(
            geographic_scope="region:EU",
            platform=platform,
            media_type=_media_type(ad),
            period_start=period_start,
            period_end=period_end,
        )
        if eu_scope.is_comparable:
            eu_evidence = AdMetricEvidence(
                spend_min=None,
                spend_max=None,
                currency=None,
                impressions_min=None,
                impressions_max=None,
                reach_min=None,
                reach_max=None,
                eu_total_reach=ad.eu_total_reach,
                estimated_audience_size=None,
                metric_scope=eu_scope,
                source_provider=ad.provider,
                observed_at=observed_at,
                source_updated_at=observed_at,
                evidence_reference=f"gateway:{ad.provider}:{ad.library_id}:eu_reach",
                spend_classification="SOURCE_ESTIMATED",
                impressions_classification="SOURCE_ESTIMATED",
                reach_classification="SOURCE_ESTIMATED",
                performance_classification="SOURCE_ESTIMATED",
                data_quality="partial",
            )

    # Return country evidence if available, otherwise EU evidence
    return country_evidence or eu_evidence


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
