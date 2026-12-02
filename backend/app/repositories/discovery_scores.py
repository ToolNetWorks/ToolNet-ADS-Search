"""SQL read guards for persisted TASK 10 evidence consumed by Discovery."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Date, Integer, String, and_, cast, exists, func, literal, select
from sqlalchemy.orm import aliased

from backend.app.models import AdTrackingSnapshot, Advertisement, AdvertisementSource
from backend.app.repositories.source_policy import advertisement_source_policy_predicate


@dataclass(frozen=True)
class DiscoveryScoreRequirements:
    """Validated thresholds supplied by the existing scoring configuration."""

    min_baseline_days: int
    min_current_days: int
    min_coverage_ratio: float
    max_staleness_hours: int
    ready_min_score: float
    breakout_min_score: float


def discovery_score_predicate(score: Any, criteria: Any) -> Any:
    """Require real, currently authorized baseline/current snapshots, without rescoring."""

    requirements = criteria.discovery_score_requirements
    if requirements is None:
        return literal(True)
    snapshot = aliased(AdTrackingSnapshot)
    dependency_ad = aliased(Advertisement)
    refs = func.jsonb_array_elements_text(score.snapshot_references["ad_snapshot_ids"]).table_valued("value")
    baseline_refs = func.jsonb_array_elements_text(score.snapshot_references["baseline_snapshot_ids"]).table_valued("value")
    policy = advertisement_source_policy_predicate(
        permitted_providers=criteria.permitted_providers, evaluated_at=criteria.evaluated_at,
        provider_allowed_countries=criteria.provider_allowed_countries, ad_model=dependency_ad)

    def verified_snapshot(references: Any, baseline: bool) -> Any:
        return exists(select(1).select_from(references).join(snapshot, cast(snapshot.id, String) == references.c.value)
            .join(dependency_ad, dependency_ad.id == snapshot.advertisement_id).where(
                snapshot.advertisement_id == score.advertisement_id,
                snapshot.provider.in_(sorted(criteria.permitted_providers)),
                snapshot.data_quality == "verified", snapshot.observed_at <= score.calculated_at,
                snapshot.snapshot_date >= (score.window_start - timedelta(days=7) if baseline else score.window_start),
                snapshot.snapshot_date <= (score.window_start - timedelta(days=1) if baseline else score.window_end),
                policy).correlate(score))

    # Context aggregates may include other ads: revoking any such source withholds the cached score.
    bad_ad = aliased(Advertisement)
    bad_source = aliased(AdvertisementSource)
    invalid_context_source = exists(select(1).select_from(bad_source).join(bad_ad, bad_ad.id == bad_source.advertisement_id).where(
        bad_source.provider.in_(select(func.jsonb_array_elements_text(score.evaluated_providers))),
        ~advertisement_source_policy_predicate(permitted_providers=criteria.permitted_providers,
            evaluated_at=criteria.evaluated_at, provider_allowed_countries=criteria.provider_allowed_countries,
            ad_model=bad_ad)).correlate(score))
    coverage = score.data_coverage
    return and_(
        score.calculated_at <= criteria.evaluated_at,
        score.report_cutoff == criteria.evaluated_at.date(),
        score.window_end == criteria.evaluated_at.date(),
        score.window_start == criteria.evaluated_at.date() - timedelta(days=6),
        score.latest_confirmed_at >= criteria.evaluated_at - timedelta(hours=requirements.max_staleness_hours),
        score.latest_confirmed_at <= criteria.evaluated_at,
        func.jsonb_array_length(score.evidence_references) > 0,
        func.jsonb_array_length(score.evaluated_providers) > 0,
        cast(coverage["baseline_coverage"]["observed_days"].as_string(), Integer) >= requirements.min_baseline_days,
        cast(coverage["current_coverage"]["observed_days"].as_string(), Integer) >= requirements.min_current_days,
        cast(coverage["baseline_coverage"]["window_end"].as_string(), Date) == score.window_start - timedelta(days=1),
        cast(coverage["baseline_coverage"]["window_start"].as_string(), Date) == score.window_start - timedelta(days=7),
        coverage["total_coverage_ratio"].as_float() >= requirements.min_coverage_ratio,
        verified_snapshot(refs, False), verified_snapshot(baseline_refs, True), ~invalid_context_source,
    )
