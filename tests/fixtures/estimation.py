"""Synthetic LOCAL TEST ONLY benchmarks; these are not market CPM/frequency data."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from backend.app.schemas.metrics import (
    AdMetricEvidence,
    MetricComparisonContext,
    MetricScope,
)
from backend.app.services.analytics.estimation import BenchmarkRegistry, MetricBenchmark

ESTIMATION_NOW = datetime(2026, 12, 2, 12, tzinfo=UTC)


def make_metric_scope(**overrides: Any) -> MetricScope:
    values: dict[str, Any] = {
        "geographic_scope": "country:VN", "platform": "meta", "media_type": "image",
        "period_start": date(2026, 11, 1), "period_end": date(2026, 11, 30),
    }
    values.update(overrides)
    return MetricScope(**values)


def make_metric_context(**overrides: Any) -> MetricComparisonContext:
    values: dict[str, Any] = {"source_provider": "meta_official", "metric_scope": make_metric_scope(), "currency": "USD"}
    values.update(overrides)
    return MetricComparisonContext(**values)


def make_metric_evidence(**overrides: Any) -> AdMetricEvidence:
    values: dict[str, Any] = {
        "impressions_min": 1000, "impressions_max": 2000, "metric_scope": make_metric_scope(),
        "source_provider": "meta_official", "observed_at": ESTIMATION_NOW,
        "evidence_reference": "offline-fixture-only:source-metrics", "data_quality": "verified",
    }
    values.update(overrides)
    return AdMetricEvidence(**values)


def make_metric_benchmark(**overrides: Any) -> MetricBenchmark:
    values: dict[str, Any] = {
        "kind": "cpm", "geographic_scope": "country:VN", "platform": "meta", "media_type": "image",
        "currency": "USD", "lower_bound": Decimal(2), "upper_bound": Decimal(5),
        "valid_from": datetime(2026, 11, 1, tzinfo=UTC), "valid_until": datetime(2027, 1, 1, tzinfo=UTC),
        "source_reference": "offline-fixture-only:synthetic-benchmark-not-market-data",
        "methodology": "Synthetic local test arithmetic fixture; never a production benchmark.",
        "benchmark_version": "fixture-cpm-v1", "configuration_version": "fixture-config-v1", "verified": True,
    }
    if overrides.get("kind", "cpm") in ("cpm", "frequency"):
        values.update(data_source_type="OBSERVED", sample_size=3,
                      observation_period_start=date(2026, 10, 1), observation_period_end=date(2026, 10, 31))
    values.update(overrides)
    return MetricBenchmark(**values)


def make_benchmark_registry() -> BenchmarkRegistry:
    return BenchmarkRegistry((
        make_metric_benchmark(),
        make_metric_benchmark(kind="frequency", currency=None, lower_bound=Decimal(2), upper_bound=Decimal(4), benchmark_version="fixture-frequency-v1"),
        make_metric_benchmark(kind="daily_impressions", currency=None, lower_bound=Decimal(500), upper_bound=Decimal(2000), benchmark_version="fixture-daily-v1"),
    ))
