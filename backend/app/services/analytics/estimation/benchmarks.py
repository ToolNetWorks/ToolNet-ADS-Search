"""Immutable injected benchmark configuration. Empty by default and no I/O."""

from collections.abc import Sequence
from datetime import UTC, datetime, time
from typing import Literal

from backend.app.schemas.metrics import MetricComparisonContext, metric_fingerprint
from backend.app.services.analytics.estimation.schemas import MetricBenchmark


class BenchmarkRegistry:
    def __init__(self, benchmarks: Sequence[MetricBenchmark] = ()) -> None:
        self.benchmarks = tuple(benchmarks)

    @property
    def fingerprint(self) -> str:
        return metric_fingerprint(sorted((item.model_dump(mode="json") for item in self.benchmarks), key=metric_fingerprint))

    def resolve(
        self, *, kind: Literal["cpm", "frequency", "ctr", "conversation_rate", "cpc", "cost_per_conversation"],
        context: MetricComparisonContext, calculated_at: datetime,
    ) -> tuple[MetricBenchmark | None, str]:
        candidates = [item for item in self.benchmarks if item.kind == kind]
        if not candidates:
            return None, f"missing_verified_{kind}_benchmark"
        scope = context.metric_scope
        candidates = [item for item in candidates if item.verified]
        if not candidates:
            return None, "benchmark_unverified"
        candidates = [item for item in candidates if (
            item.geographic_scope == scope.geographic_scope and item.platform == scope.platform
            and (item.media_type is None or item.media_type == scope.media_type)
            and (item.industry is None or item.industry == scope.industry)
            and (item.ad_objective is None or item.ad_objective == scope.ad_objective)
        )]
        if not candidates:
            return None, "benchmark_scope_mismatch"
        if kind in {"cpm", "cpc", "cost_per_conversation"}:
            candidates = [item for item in candidates if item.currency == context.currency]
            if not candidates:
                return None, "benchmark_currency_mismatch"
        assert scope.period_start is not None and scope.period_end is not None
        period_start = datetime.combine(scope.period_start, time.min, UTC)
        period_end = datetime.combine(scope.period_end, time.max, UTC)
        candidates = [item for item in candidates if (
            item.valid_from <= calculated_at < item.valid_until
            and item.valid_from <= period_start and period_end < item.valid_until
        )]
        if not candidates:
            return None, "benchmark_expired_or_period_mismatch"
        if len(candidates) != 1:
            return None, "ambiguous_benchmark_configuration"
        return candidates[0], "verified_benchmark"
