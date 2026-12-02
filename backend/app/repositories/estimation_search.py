"""Scoped estimate joins; ordinary searches do not touch estimation tables."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import Numeric, Select, and_, cast, literal
from sqlalchemy.orm import aliased

from backend.app.models import Advertisement
from backend.app.models.estimation import AdvertisementMetricEstimate
from backend.app.repositories.estimation import estimate_validity_predicate
from backend.app.schemas.metrics import (
    REACH_FORMULA_VERSION,
    SPEND_FORMULA_VERSION,
    MetricComparisonContext,
)


def join_metric_estimates(
    statement: Select[Any], *, context: MetricComparisonContext | None,
    permitted_providers: frozenset[str], provider_allowed_countries: Mapping[str, frozenset[str] | None],
    evaluated_at: datetime,
) -> tuple[Select[Any], dict[str, Any]]:
    expressions: dict[str, Any] = {}
    lower: Any
    upper: Any
    payload: Any
    for metric, formula in (("spend", SPEND_FORMULA_VERSION), ("reach", REACH_FORMULA_VERSION)):
        if context is None:
            lower = upper = cast(literal(None), Numeric(24, 6))
            payload = literal(None)
        else:
            estimate = aliased(AdvertisementMetricEstimate, name=f"{metric}_estimate")
            statement = statement.outerjoin(estimate, and_(
                estimate.advertisement_id == Advertisement.id, estimate.source_provider == context.source_provider,
                estimate.scope_key == context.metric_scope.key, estimate.metric_name == metric,
                estimate.currency == ((context.currency or "") if metric == "spend" else ""),
                estimate.formula_version == formula,
                estimate_validity_predicate(estimate, permitted_providers=permitted_providers,
                    provider_allowed_countries=provider_allowed_countries, evaluated_at=evaluated_at),
            ))
            lower, upper, payload = estimate.lower_bound, estimate.upper_bound, estimate.payload
        expressions[f"estimated_{metric}"] = lower
        statement = statement.add_columns(
            lower.label(f"estimated_{metric}_min"), upper.label(f"estimated_{metric}_max"),
            payload.label(f"estimated_{metric}_payload"),
        )
    return statement, expressions
