"""Immutable injected benchmark configuration. Empty by default and no I/O."""

from collections.abc import Sequence
from datetime import UTC, datetime, time
from typing import Any, Literal

from backend.app.schemas.metrics import MetricComparisonContext, metric_fingerprint
from backend.app.services.analytics.estimation.schemas import (
    MONETARY_BENCHMARK_KINDS,
    BenchmarkKind,
    MetricBenchmark,
)

_OPTIONAL_FP_FIELDS = (
    "budget_basis",
    "conversion_basis",
    "publisher_platform",
    "sample_size",
    "confidence_level",
    "observation_period_start",
    "observation_period_end",
    "last_updated",
    "formula_version",
)


def _fingerprint_item(item: MetricBenchmark) -> dict[str, Any]:
    data = item.model_dump(mode="json")
    for field in _OPTIONAL_FP_FIELDS:
        if data.get(field) is None:
            data.pop(field, None)
    # Historical budgets without a measurement basis can no longer support an ad estimate.
    if item.kind == "daily_budget":
        data["budget_basis"] = item.budget_basis
    if data.get("data_source_type") == "ADMIN_CONFIGURED":
        data.pop("data_source_type", None)
    return data


def _specificity_score(item: MetricBenchmark, publisher_platform: str | None) -> int:
    score = 0
    if item.media_type is not None:
        score += 1
    if item.industry is not None:
        score += 1
    if item.ad_objective is not None:
        score += 1
    if publisher_platform is not None and item.publisher_platform == publisher_platform:
        score += 1
    return score


class BenchmarkRegistry:
    def __init__(self, benchmarks: Sequence[MetricBenchmark] = ()) -> None:
        self.benchmarks = tuple(benchmarks)

    @property
    def fingerprint(self) -> str:
        return metric_fingerprint(
            sorted((_fingerprint_item(item) for item in self.benchmarks), key=metric_fingerprint)
        )

    def delivery_benchmarks(self) -> "BenchmarkRegistry":
        """Ad cost and reach estimates require measured CPM/frequency with a dated sample."""
        return BenchmarkRegistry(tuple(item for item in self.benchmarks
            if item.kind not in {"cpm", "frequency"}
            or (item.data_source_type == "OBSERVED" and item.sample_size
                and item.observation_period_start and item.observation_period_end)))

    def resolve(
        self,
        *,
        kind: BenchmarkKind,
        context: MetricComparisonContext,
        calculated_at: datetime,
        publisher_platform: str | None = None,
        budget_purpose: Literal["ad_estimate", "simulation"] | None = None,
        require_conversion_basis: bool = False,
    ) -> tuple[MetricBenchmark | None, str]:
        candidates = [item for item in self.benchmarks if item.kind == kind]
        if not candidates:
            return None, f"missing_verified_{kind}_benchmark"
        scope = context.metric_scope
        candidates = [
            item for item in candidates if item.verified and item.data_source_type != "UNAVAILABLE"
            and (item.observation_period_end is None or item.observation_period_end <= calculated_at.date())
        ]
        if not candidates:
            return None, "benchmark_unverified"
        if budget_purpose == "ad_estimate":
            candidates = [item for item in candidates if item.budget_basis == "per_ad_day"
                          and item.data_source_type == "OBSERVED" and item.sample_size
                          and item.observation_period_end is not None and item.base_value is not None]
            if not candidates:
                return None, "missing_observed_per_ad_daily_budget"
        elif budget_purpose == "simulation":
            candidates = [item for item in candidates if item.budget_basis is not None]
            if not candidates:
                return None, "missing_budget_assumption"
        if require_conversion_basis:
            candidates = [item for item in candidates if item.conversion_basis is not None]
            if not candidates:
                return None, "missing_conversion_basis"
        norm_pub = publisher_platform.strip().casefold() if publisher_platform else None
        candidates = [
            item
            for item in candidates
            if (
                item.geographic_scope == scope.geographic_scope
                and item.platform == scope.platform
                and (item.media_type is None or item.media_type == scope.media_type)
                and (item.industry is None or item.industry == scope.industry)
                and (item.ad_objective is None or item.ad_objective == scope.ad_objective)
                and (
                    item.publisher_platform is None
                    or item.publisher_platform == "all"
                    or (norm_pub is not None and item.publisher_platform.casefold() == norm_pub)
                )
            )
        ]
        if not candidates:
            return None, "benchmark_scope_mismatch"
        if kind in MONETARY_BENCHMARK_KINDS:
            candidates = [item for item in candidates if item.currency == context.currency]
            if not candidates:
                return None, "benchmark_currency_mismatch"
        assert scope.period_start is not None and scope.period_end is not None
        period_start = datetime.combine(scope.period_start, time.min, UTC)
        period_end = datetime.combine(scope.period_end, time.max, UTC)
        candidates = [
            item
            for item in candidates
            if (
                item.valid_from <= calculated_at < item.valid_until
                and item.valid_from <= period_start
                and period_end < item.valid_until
            )
        ]
        if not candidates:
            return None, "benchmark_expired_or_period_mismatch"
        if len(candidates) > 1:
            max_score = max(_specificity_score(item, norm_pub) for item in candidates)
            top = [item for item in candidates if _specificity_score(item, norm_pub) == max_score]
            empirical = [item for item in top if item.data_source_type == "OBSERVED" and item.sample_size and item.observation_period_end]
            top = empirical or top
            if len(top) != 1:
                return None, "ambiguous_benchmark_configuration"
            return top[0], "verified_benchmark"
        return candidates[0], "verified_benchmark"

    def resolve_for_planner(
        self,
        *,
        kind: BenchmarkKind,
        context: MetricComparisonContext,
        evaluated_at: datetime,
        publisher_platform: str | None = None,
    ) -> tuple[MetricBenchmark | None, str]:
        """Resolve an active verified benchmark for forward-looking campaign budgets."""
        strict, reason = self.resolve(
            kind=kind,
            context=context,
            calculated_at=evaluated_at,
            publisher_platform=publisher_platform,
        )
        if strict is not None:
            return strict, reason
        if reason != "benchmark_expired_or_period_mismatch":
            return None, reason

        # Forward planning outside rigid period_start..period_end containment can still match
        # active verified benchmarks covering evaluated_at unless expired.
        scope = context.metric_scope
        norm_pub = publisher_platform.strip().casefold() if publisher_platform else None
        active = [
            item
            for item in self.benchmarks
            if (
                item.kind == kind
                and item.verified and item.data_source_type != "UNAVAILABLE"
                and (item.observation_period_end is None or item.observation_period_end <= evaluated_at.date())
                and item.geographic_scope == scope.geographic_scope
                and item.platform == scope.platform
                and (item.media_type is None or item.media_type == scope.media_type)
                and (item.industry is None or item.industry == scope.industry)
                and (item.ad_objective is None or item.ad_objective == scope.ad_objective)
                and (
                    item.publisher_platform is None
                    or item.publisher_platform == "all"
                    or (norm_pub is not None and item.publisher_platform.casefold() == norm_pub)
                )
                and (kind not in MONETARY_BENCHMARK_KINDS or item.currency == context.currency)
                and item.valid_from <= evaluated_at < item.valid_until
            )
        ]
        if not active:
            return None, "benchmark_expired_or_period_mismatch"
        if len(active) > 1:
            max_score = max(_specificity_score(item, norm_pub) for item in active)
            top = [item for item in active if _specificity_score(item, norm_pub) == max_score]
            if len(top) != 1:
                return None, "ambiguous_benchmark_configuration"
            return top[0], "verified_benchmark"
        return active[0], "verified_benchmark"

    def suggest_active(
        self,
        *,
        context: MetricComparisonContext,
        evaluated_at: datetime,
        publisher_platform: str | None = None,
    ) -> dict[str, tuple[MetricBenchmark | None, str]]:
        """Suggest active verified benchmarks per planning parameter without inventing missing values."""
        kinds: tuple[BenchmarkKind, ...] = (
            "daily_budget",
            "cpm",
            "frequency",
            "ctr",
            "conversation_rate",
            "cpc",
            "cost_per_conversation",
        )
        return {
            kind: self.resolve_for_planner(
                kind=kind,
                context=context,
                evaluated_at=evaluated_at,
                publisher_platform=publisher_platform,
            )
            for kind in kinds
        }
