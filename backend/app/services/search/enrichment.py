"""Missing source evidence and identity-safe, per-field search enrichment."""

from typing import Any

from backend.app.schemas.ads import NormalizedAd

GROUPS = {
    "content": ("body", "title", "description"),
    "media": ("media", "images", "videos"),
    "variants": ("creative_variants", "ad_variant_count", "has_multiple_versions", "creative_count"),
    "fanpage": ("page_name",),
    "landing_page": ("landing_url",),
    "cta": ("cta_text", "cta_type"),
    "reach": ("total_reach", "global_reach", "eu_total_reach", "uk_total_reach", "total_reach_by_location"),
    "targeting": ("target_gender", "target_ages", "target_age_min", "target_locations", "target_countries", "included_locations"),
    "demographics": ("age_country_gender_reach_breakdown", "eu_demographic_breakdown", "demographic_distribution"),
    "beneficiary_payer": ("beneficiary_payers", "beneficiary", "payer", "beneficiaries", "payers", "paid_for_by"),
    "performance": ("impressions", "spend", "spend_min", "clicks", "ctr", "frequency", "video_views", "engagement", "cpc", "cpm"),
}

_METADATA = frozenset({
    "provider", "data_sources", "field_sources", "field_provenance", "field_status", "media_sources",
    "data_completeness", "missing_fields", "enrichment_status", "observed_at",
})


def _supplied(ad: NormalizedAd, key: str) -> bool:
    value = getattr(ad, key)
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return value not in ([], {}) or ad.field_status.get(key) == "available_empty"


def missing_groups(ad: NormalizedAd) -> set[str]:
    return {group for group, keys in GROUPS.items() if not any(_supplied(ad, key) for key in keys)}


def merge_official_ad(primary: NormalizedAd, secondary: NormalizedAd) -> NormalizedAd:
    if not primary.page_id or (primary.library_id, primary.page_id) != (secondary.library_id, secondary.page_id):
        return primary
    supplied = {key for key in NormalizedAd.model_fields if key not in _METADATA and _supplied(primary, key)}
    additions = {key for key in NormalizedAd.model_fields if key not in _METADATA
                 and key not in supplied and _supplied(secondary, key)}
    if not additions:
        return primary
    owners = dict.fromkeys(supplied, primary.provider)
    owners.update({key: secondary.provider for key in additions})
    provenance: dict[str, dict[str, Any]] = {}
    for ad, keys in ((primary, supplied), (secondary, additions)):
        for key in keys:
            info = dict(ad.field_provenance.get(key, {}))
            if ad.observed_at:
                info.setdefault("observed_at", ad.observed_at)
            if info:
                provenance[key] = info
    return NormalizedAd.model_validate({
        **primary.model_dump(), **secondary.model_dump(include=additions), "provider": "auto",
        "data_sources": [primary.provider, secondary.provider], "field_sources": owners,
        "field_provenance": provenance, "media_sources": {m.url: secondary.provider for m in secondary.media}
        if "media" in additions else primary.media_sources,
        "field_status": {**primary.field_status, **{k: v for k, v in secondary.field_status.items() if k in additions}},
    })
