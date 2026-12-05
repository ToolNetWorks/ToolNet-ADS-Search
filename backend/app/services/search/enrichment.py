"""Missing source evidence and identity-safe, per-field search enrichment."""

from typing import Any

from backend.app.schemas.ads import AdMedia, NormalizedAd

GROUPS = {
    "content": ("body", "title", "description"),
    "media": ("media", "images", "videos"),
    "variants": ("creative_variants",),
    "fanpage": ("page_avatar_url", "page_likes", "page_categories", "advertiser_information"),
    "landing_page": ("landing_url",),
    "cta": ("cta_text", "cta_type"),
    "reach": ("total_reach", "global_reach", "eu_total_reach", "uk_total_reach", "vn_total_reach", "total_reach_by_location"),
    "targeting": ("target_gender", "target_ages", "target_age_min", "target_locations", "target_countries", "included_locations"),
    "demographics": ("age_country_gender_reach_breakdown", "eu_demographic_breakdown", "demographic_distribution"),
    "beneficiary_payer": ("beneficiary_payers", "beneficiary", "payer", "beneficiaries", "payers", "paid_for_by"),
    "performance": ("impressions", "spend", "spend_min", "spend_max", "clicks", "ctr", "frequency", "video_views", "engagement", "cpc", "cpm"),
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
    missing = {group for group, keys in GROUPS.items() if not any(_supplied(ad, key) for key in keys)}
    if not _supplied(ad, "page_name"):
        missing.add("fanpage")
    video = bool(ad.videos) or any(item.type == "video" for item in ad.media)
    if ad.display_format and "video" in ad.display_format.casefold() and not video:
        missing.add("media")
    if video and not ad.thumbnails and not any(item.thumbnail_url for item in ad.media if item.type == "video"):
        missing.add("thumbnails")
    return missing


def merge_official_ad(primary: NormalizedAd, secondary: NormalizedAd) -> NormalizedAd:
    if not primary.page_id or (primary.library_id, primary.page_id) != (secondary.library_id, secondary.page_id):
        return primary
    supplied = {key for key in NormalizedAd.model_fields if key not in _METADATA and _supplied(primary, key)}
    additions = {key for key in NormalizedAd.model_fields if key not in _METADATA
                 and key not in supplied and _supplied(secondary, key)}
    spend_fields = {"spend", "spend_min", "spend_max", "spend_text"}
    if supplied & spend_fields:
        additions -= spend_fields | {"currency"}
    elif primary.currency and secondary.currency != primary.currency:
        additions -= spend_fields | {"cpm", "cpc"}
    media, media_owners = _merge_media(primary, secondary)
    if not additions and media == primary.media:
        return primary
    owners = {key: primary.field_sources.get(key, primary.provider) for key in supplied}
    owners.update({key: secondary.field_sources.get(key, secondary.provider) for key in additions})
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
        "data_sources": sorted((set(owners.values()) | set(media_owners.values())) - {"auto"}), "field_sources": owners,
        "field_provenance": provenance, "media": media, "media_sources": media_owners,
        "field_status": {**primary.field_status, **{k: v for k, v in secondary.field_status.items() if k in additions}},
    })


def _merge_media(primary: NormalizedAd, secondary: NormalizedAd) -> tuple[list[AdMedia], dict[str, str]]:
    media = {(item.type, item.url): item for item in primary.media}
    owners = dict(primary.media_sources)
    for item in primary.media:
        owners.setdefault(item.url, primary.field_sources.get("media", primary.provider))
        if item.thumbnail_url:
            owners.setdefault(item.thumbnail_url, owners[item.url])
    for item in secondary.media:
        owner = secondary.media_sources.get(item.url, secondary.field_sources.get("media", secondary.provider))
        existing = media.get((item.type, item.url))
        if existing is None:
            media[(item.type, item.url)] = item
            owners[item.url] = owner
            if item.thumbnail_url:
                owners[item.thumbnail_url] = secondary.media_sources.get(item.thumbnail_url, owner)
            continue
        if not existing.thumbnail_url and item.thumbnail_url:
            media[(item.type, item.url)] = existing.model_copy(update={"thumbnail_url": item.thumbnail_url})
            owners[item.thumbnail_url] = secondary.media_sources.get(item.thumbnail_url, owner)
    return list(media.values()), owners
