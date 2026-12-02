"""Pure bounded window parsing, gap coverage evaluation, and growth comparison."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from backend.app.services.analytics.history.exceptions import InvalidHistoryQueryError
from backend.app.services.analytics.history.schemas import (
    ComparisonScopeSpec,
    DataCoverage,
    GrowthSummaryMetrics,
    HistoryWindowPreset,
    MetricDelta,
    PeriodComparison,
)

WINDOW_PRESET_DAYS: dict[str, int] = {
    "5d": 5,
    "7d": 7,
    "14d": 14,
    "30d": 30,
}
MAX_HISTORY_WINDOW_DAYS = 90


@dataclass(frozen=True)
class ResolvedHistoryWindow:
    preset: HistoryWindowPreset
    window_days: int
    current_start: date
    current_end: date
    baseline_start: date
    baseline_end: date


def resolve_history_window(
    *,
    window_preset: HistoryWindowPreset = "7d",
    start_date: date | None = None,
    end_date: date | None = None,
    as_of_date: date,
) -> ResolvedHistoryWindow:
    """Resolve preset (`5d|7d|14d|30d`) or bounded custom range without unbounded scans."""

    if start_date is not None or end_date is not None:
        if start_date is None or end_date is None:
            raise InvalidHistoryQueryError()
        if start_date > end_date or end_date > as_of_date:
            raise InvalidHistoryQueryError()
        window_days = (end_date - start_date).days + 1
        if window_days < 1 or window_days > MAX_HISTORY_WINDOW_DAYS:
            raise InvalidHistoryQueryError()
        if window_preset != "custom":
            expected_days = WINDOW_PRESET_DAYS.get(window_preset)
            if expected_days != window_days:
                raise InvalidHistoryQueryError()
        current_start = start_date
        current_end = end_date
        resolved_preset: HistoryWindowPreset = "custom"
    else:
        if window_preset not in WINDOW_PRESET_DAYS:
            raise InvalidHistoryQueryError()
        window_days = WINDOW_PRESET_DAYS[window_preset]
        current_end = as_of_date
        current_start = as_of_date - timedelta(days=window_days - 1)
        resolved_preset = window_preset

    baseline_end = current_start - timedelta(days=1)
    baseline_start = baseline_end - timedelta(days=window_days - 1)
    return ResolvedHistoryWindow(
        preset=resolved_preset,
        window_days=window_days,
        current_start=current_start,
        current_end=current_end,
        baseline_start=baseline_start,
        baseline_end=baseline_end,
    )


def evaluate_data_coverage(
    *,
    window_start: date,
    window_end: date,
    observed_dates: Sequence[date],
) -> DataCoverage:
    """Compute exact observed vs missing snapshot dates without interpolation."""

    requested_days = (window_end - window_start).days + 1
    if requested_days < 1:
        raise InvalidHistoryQueryError()

    observed_set = {day for day in observed_dates if window_start <= day <= window_end}
    missing = [
        window_start + timedelta(days=offset)
        for offset in range(requested_days)
        if (window_start + timedelta(days=offset)) not in observed_set
    ]
    observed_count = len(observed_set)
    ratio = round(observed_count / requested_days, 4)
    return DataCoverage(
        window_start=window_start,
        window_end=window_end,
        requested_days=requested_days,
        observed_days=observed_count,
        missing_days=len(missing),
        coverage_ratio=ratio,
        has_gaps=bool(missing),
        missing_observation_dates=missing,
        interpolated=False,
    )


def compute_metric_delta(
    current: int | None,
    baseline: int | None,
    *,
    sufficient: bool,
    compatible: bool,
) -> MetricDelta:
    """Compute absolute & percentage delta returning None when baseline<=0 or invalid."""

    if not compatible:
        return MetricDelta(
            current=None,
            baseline=None,
            absolute_change=None,
            percentage_change=None,
            basis="incompatible_scope",
        )
    if not sufficient or current is None or baseline is None:
        return MetricDelta(
            current=current,
            baseline=baseline,
            absolute_change=None,
            percentage_change=None,
            basis="insufficient_data",
        )
    absolute = current - baseline
    if baseline <= 0:
        return MetricDelta(
            current=current,
            baseline=baseline,
            absolute_change=absolute,
            percentage_change=None,
            basis="zero_or_invalid_baseline",
        )
    pct = round((absolute / baseline) * 100.0, 4)
    return MetricDelta(
        current=current,
        baseline=baseline,
        absolute_change=absolute,
        percentage_change=pct,
        basis="relative_to_baseline",
    )


_METRIC_FIELDS: tuple[str, ...] = (
    "observed_ads",
    "active_ads",
    "stopped_ads",
    "unknown_status_ads",
    "newly_launched_ads",
    "newly_discovered_ads",
    "creative_groups",
    "exact_duplicate_ads",
    "near_duplicate_ads",
    "fanpage_related_ads",
    "domain_related_ads",
)


def are_scopes_compatible(
    baseline_scope: ComparisonScopeSpec,
    current_scope: ComparisonScopeSpec,
) -> tuple[bool, str | None]:
    """Verify two windows or snapshot scopes may be meaningfully compared."""

    if baseline_scope.entity_type != current_scope.entity_type:
        return False, "entity_type_mismatch"
    if baseline_scope.entity_key != current_scope.entity_key:
        return False, "entity_key_mismatch"
    if baseline_scope.window_days != current_scope.window_days:
        return False, "window_duration_mismatch"
    if baseline_scope.platform != current_scope.platform:
        return False, "platform_scope_mismatch"
    if baseline_scope.country != current_scope.country:
        return False, "country_scope_mismatch"
    if set(baseline_scope.permitted_providers) != set(
        current_scope.permitted_providers
    ):
        return False, "provider_policy_scope_mismatch"
    return True, None


def build_period_comparison(
    *,
    current_metrics: GrowthSummaryMetrics | None,
    baseline_metrics: GrowthSummaryMetrics | None,
    current_coverage: DataCoverage | None,
    baseline_coverage: DataCoverage | None,
    current_scope: ComparisonScopeSpec,
    baseline_scope: ComparisonScopeSpec,
) -> PeriodComparison:
    """Compare current vs baseline summaries under strict sufficiency & compatibility checks."""

    compatible, reason = are_scopes_compatible(baseline_scope, current_scope)
    if not compatible:
        deltas = {
            name: compute_metric_delta(None, None, sufficient=False, compatible=False)
            for name in _METRIC_FIELDS
        }
        return PeriodComparison(
            comparison_status="incompatible_scope",
            has_sufficient_data=False,
            is_scope_compatible=False,
            incompatibility_reason=reason,
            baseline_start=baseline_coverage.window_start if baseline_coverage else None,
            baseline_end=baseline_coverage.window_end if baseline_coverage else None,
            current_start=current_coverage.window_start if current_coverage else None,
            current_end=current_coverage.window_end if current_coverage else None,
            **deltas,
        )

    sufficient = (
        current_metrics is not None
        and baseline_metrics is not None
        and current_coverage is not None
        and baseline_coverage is not None
        and current_coverage.observed_days >= 1
        and baseline_coverage.observed_days >= 1
    )
    if not sufficient:
        deltas = {
            name: compute_metric_delta(
                getattr(current_metrics, name) if current_metrics is not None else None,
                getattr(baseline_metrics, name) if baseline_metrics is not None else None,
                sufficient=False,
                compatible=True,
            )
            for name in _METRIC_FIELDS
        }
        return PeriodComparison(
            comparison_status="insufficient_data",
            has_sufficient_data=False,
            is_scope_compatible=True,
            incompatibility_reason=None,
            baseline_start=baseline_coverage.window_start if baseline_coverage else None,
            baseline_end=baseline_coverage.window_end if baseline_coverage else None,
            current_start=current_coverage.window_start if current_coverage else None,
            current_end=current_coverage.window_end if current_coverage else None,
            **deltas,
        )

    assert current_metrics is not None and baseline_metrics is not None
    assert current_coverage is not None and baseline_coverage is not None
    deltas = {
        name: compute_metric_delta(
            getattr(current_metrics, name),
            getattr(baseline_metrics, name),
            sufficient=True,
            compatible=True,
        )
        for name in _METRIC_FIELDS
    }
    return PeriodComparison(
        comparison_status="computed",
        has_sufficient_data=True,
        is_scope_compatible=True,
        incompatibility_reason=None,
        baseline_start=baseline_coverage.window_start,
        baseline_end=baseline_coverage.window_end,
        current_start=current_coverage.window_start,
        current_end=current_coverage.window_end,
        **deltas,
    )
