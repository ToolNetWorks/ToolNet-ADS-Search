"""Retain normalized transparency under the same source/media storage grants."""

from datetime import datetime
from typing import Any

from backend.app.schemas.ad_transparency import AdTransparency
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.metrics import AdMetricEvidence, MetricScope
from backend.app.services.collector.policy import SourceStoragePolicy
from backend.app.services.collector.source_metrics import metric_media_type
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


def regional_reach_evidence(ad: NormalizedAd, *, platform: str, observed_at: datetime) -> list[AdMetricEvidence]:
    """Retain each reported regional total in its own measurement scope."""
    totals: dict[str, tuple[int, str]] = {}
    if ad.eu_total_reach is not None:
        totals["EU"] = (ad.eu_total_reach, "eu_total_reach")
    if ad.uk_total_reach is not None:
        totals["UK"] = (ad.uk_total_reach, "uk_total_reach")
    if ad.vn_total_reach is not None:
        totals["VN"] = (ad.vn_total_reach, "vn_total_reach")
    if ad.global_reach is not None:
        totals["global"] = (ad.global_reach, "global_reach")
    records = []
    for region, (reach, field) in totals.items():
        geography = {"VN": "country:VN", "global": "global"}.get(region, f"region:{region}")
        info = ad.field_provenance.get(field, {})
        try:
            stamp = datetime.fromisoformat(str(info["observed_at"])) if info.get("observed_at") else observed_at
            scope = MetricScope(geographic_scope=geography, platform=platform, media_type=metric_media_type(ad),
                                period_start=info.get("period_start"), period_end=info.get("period_end"))
        except (TypeError, ValueError):
            continue
        if stamp.tzinfo is None or (scope.period_end and scope.period_end > stamp.date()):
            continue
        if field == "eu_total_reach":
            record = source_reach_evidence(ad, platform=platform, observed_at=stamp)
            records.append(record.model_copy(update={"metric_scope": scope}))
            continue
        records.append(AdMetricEvidence(
            reach_min=reach, reach_max=reach, metric_scope=scope,
            source_provider=ad.field_sources.get(field, ad.provider), observed_at=stamp,
            evidence_reference=f"gateway:{ad.provider}:{ad.library_id}:{field}:{region}",
            reach_classification="SOURCE_ESTIMATED", data_quality="partial",
        ))
    return records


def transparency_for_storage(ad: NormalizedAd, policy: SourceStoragePolicy) -> dict[str, Any]:
    facts = AdTransparency.model_validate(ad.model_dump()).model_dump(mode="json", exclude_none=True)
    # Source text from Details takes precedence over sparse Search observations.
    for key in ("title", "body", "description", "cta_text", "page_name"):
        value = getattr(ad, key)
        if value and isinstance(value, str) and value.strip():
            facts[key] = value
    facts = {key: value for key, value in facts.items() if value not in ([], {}) or ad.field_status.get(key) == "available_empty"}
    if not any(key not in {"observed_at", "field_sources"} for key in facts):
        return {}
    sanitized = _sanitize_links(facts, policy)
    retained = {key: value for key, value in sanitized.items() if value is not None}
    metadata = {"field_sources", "field_provenance", "field_status", "data_sources", "media_sources",
                "observed_at", "data_completeness", "enrichment_status", "missing_fields"}
    retained["field_sources"] = {key: ad.field_sources.get(key, ad.provider) for key in retained if key not in metadata}
    return bounded_transparency(retained)


def _sanitize_links(value: Any, policy: SourceStoragePolicy) -> Any:
    if isinstance(value, list):
        return [clean for item in value if (clean := _sanitize_links(item, policy)) is not None]
    if isinstance(value, dict):
        return {
            key: _sanitize_links(item, policy) for key, item in value.items()
            if (not key.lower().startswith(("http:", "https:")) or _sanitize_links(key, policy) == key)
        }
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
