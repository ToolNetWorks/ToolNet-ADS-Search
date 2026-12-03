"""Retain normalized transparency under the same source/media storage grants."""

from datetime import datetime
from typing import Any

from backend.app.schemas.ad_transparency import AdTransparency
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.metrics import AdMetricEvidence, MetricScope
from backend.app.services.collector.policy import SourceStoragePolicy
from backend.app.utils.transparency_storage import bounded_transparency
from backend.app.utils.url_safety import (
    cdn_media_url_for_storage,
    is_approved_cdn_media_url,
    public_url_for_storage,
)


def source_reach_evidence(ad: NormalizedAd, *, platform: str, observed_at: datetime) -> AdMetricEvidence:
    return AdMetricEvidence(
        eu_total_reach=ad.eu_total_reach,
        metric_scope=MetricScope(geographic_scope="region:EU", platform=platform),
        source_provider=ad.field_sources.get("eu_total_reach", ad.provider),
        observed_at=observed_at,
        evidence_reference=f"gateway:{ad.provider}:{ad.library_id}:eu_total_reach",
        data_quality="partial",
    )


def transparency_for_storage(ad: NormalizedAd, policy: SourceStoragePolicy) -> dict[str, Any]:
    facts = AdTransparency.model_validate(ad.model_dump()).model_dump(exclude_none=True)
    facts = {key: value for key, value in facts.items() if value != [] and value != {}}
    if not any(key not in {"observed_at", "field_sources"} for key in facts):
        return {}
    return bounded_transparency(_sanitize_links(facts, policy))


def _sanitize_links(value: Any, policy: SourceStoragePolicy) -> Any:
    if isinstance(value, list):
        return [_sanitize_links(item, policy) for item in value]
    if isinstance(value, dict):
        return {key: _sanitize_links(item, policy) for key, item in value.items()}
    if not isinstance(value, str) or not value.lower().startswith(("http:", "https:")):
        return value
    if not policy.allow_creative_urls:
        return None
    try:
        if policy.allow_cdn_media_urls and is_approved_cdn_media_url(value):
            return cdn_media_url_for_storage(value)
        return public_url_for_storage(value)
    except ValueError:
        return None
