"""Metadata serializer for V2 Benchmark Intelligence stored cleanly inside existing Neon schema."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

_META_PREFIX = "\n<!--toolnet_bm_meta:"
_META_SUFFIX = "-->"
_DEFAULT_FORMULA_VERSION = "campaign-planner-v2.0"


def parse_benchmark_metadata(raw_methodology: str) -> tuple[str, dict[str, Any]]:
    """Split human-readable methodology from optional embedded V2 metadata marker."""
    idx = raw_methodology.rfind(_META_PREFIX)
    if idx == -1 or not raw_methodology.endswith(_META_SUFFIX):
        return raw_methodology, {}
    json_part = raw_methodology[idx + len(_META_PREFIX) : -len(_META_SUFFIX)]
    try:
        parsed = json.loads(json_part)
    except ValueError:
        return raw_methodology, {}
    if not isinstance(parsed, dict):
        return raw_methodology, {}
    return raw_methodology[:idx], parsed


def encode_benchmark_metadata(
    clean_methodology: str,
    *,
    publisher_platform: str | None = None,
    budget_basis: str | None = None,
    conversion_basis: str | None = None,
    data_source_type: str | None = None,
    sample_size: int | None = None,
    confidence_level: str | None = None,
    observation_period_start: date | None = None,
    observation_period_end: date | None = None,
    formula_version: str | None = None,
) -> str:
    """Attach optional V2 metadata marker without exceeding the 2000-char column limit."""
    base = clean_methodology.strip()
    meta: dict[str, Any] = {}
    if budget_basis:
        meta["budget_basis"] = budget_basis
    if conversion_basis:
        meta["conversion_basis"] = conversion_basis
    if publisher_platform:
        meta["publisher_platform"] = publisher_platform
    if data_source_type and data_source_type != "ADMIN_CONFIGURED":
        meta["data_source_type"] = data_source_type
    if sample_size is not None:
        meta["sample_size"] = int(sample_size)
    if confidence_level:
        meta["confidence_level"] = confidence_level
    if observation_period_start is not None:
        meta["observation_period_start"] = observation_period_start.isoformat()
    if observation_period_end is not None:
        meta["observation_period_end"] = observation_period_end.isoformat()
    if formula_version and formula_version != _DEFAULT_FORMULA_VERSION:
        meta["formula_version"] = formula_version

    if not meta:
        return base[:2000]
    suffix = f"{_META_PREFIX}{json.dumps(meta, separators=(',', ':'), sort_keys=True)}{_META_SUFFIX}"
    max_body = max(1, 2000 - len(suffix))
    return f"{base[:max_body]}{suffix}"
