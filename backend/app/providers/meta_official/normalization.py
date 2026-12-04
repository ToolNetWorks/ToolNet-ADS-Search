"""Map only documented ArchivedAd fields. Discard credential-bearing Graph URLs."""

import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

from pydantic import ValidationError

from backend.app.schemas.ads import VALID_PUBLISHER_PLATFORMS, NormalizedAd
from backend.app.utils.transparency_storage import bounded_transparency

PROVIDER = "meta_official"
FIELD_NAMES = {
    "id": "library_id", "page_id": "page_id", "page_name": "page_name",
    "ad_creative_bodies": "creative_bodies", "ad_creative_link_titles": "creative_titles",
    "ad_creative_link_descriptions": "creative_descriptions", "ad_creative_link_captions": "creative_captions",
    "ad_snapshot_url": "snapshot_url", "ad_creation_time": "creation_time",
    "ad_delivery_start_time": "start_date", "ad_delivery_stop_time": "end_date",
    "publisher_platforms": "publisher_platforms", "languages": "languages",
    "target_ages": "target_ages", "target_gender": "target_gender", "target_locations": "target_locations",
    "eu_total_reach": "eu_total_reach", "total_reach_by_location": "total_reach_by_location",
    "age_country_gender_reach_breakdown": "age_country_gender_reach_breakdown",
    "beneficiary_payers": "beneficiary_payers", "currency": "currency",
    "impressions": "impressions", "spend": "spend", "estimated_audience_size": "estimated_audience_size",
}


def _snapshot_url(value: object, library_id: str) -> str | None:
    if not isinstance(value, str):
        return None
    parts = urlsplit(value)
    if (parts.scheme != "https" or parts.netloc not in {"www.facebook.com", "facebook.com"}
            or parts.path.rstrip("/") not in {"/ads/archive/render_ad", "/ads/library"}
            or parse_qs(parts.query).get("id") != [library_id]):
        return None
    return f"https://www.facebook.com/ads/archive/render_ad/?id={library_id}"


def _range(value: object) -> dict[str, int] | None:
    if not isinstance(value, dict):
        return None
    bounds = {key: int(str(value[src])) for key, src in (("lower", "lower_bound"), ("upper", "upper_bound"))
              if re.fullmatch(r"[0-9]{1,18}", str(value.get(src)))}
    if bounds.get("lower", 0) > bounds.get("upper", bounds.get("lower", 0)):
        return None
    return bounds or None


def normalize_ad(raw: object, *, observed_at: datetime, token: str, active_status: str) -> NormalizedAd | None:
    if not isinstance(raw, dict):
        return None
    library_id, page_id = str(raw.get("id")), str(raw.get("page_id"))
    if not all(re.fullmatch(r"[0-9]{1,64}", value) for value in (library_id, page_id)):
        return None
    fields = {name: raw[key] for key, name in FIELD_NAMES.items() if raw.get(key) is not None}
    fields.update(library_id=library_id, page_id=page_id)
    fields["snapshot_url"] = _snapshot_url(fields.get("snapshot_url"), library_id)
    for key in ("spend", "impressions"):
        fields[key] = _range(fields.get(key))
    audience = fields.get("estimated_audience_size")
    if isinstance(audience, dict):
        fields["estimated_audience_size"] = _range(audience)
    elif isinstance(audience, bool) or not isinstance(audience, int):
        fields.pop("estimated_audience_size", None)
    platforms = fields.get("publisher_platforms")
    if isinstance(platforms, list):
        fields["publisher_platforms"] = [p.lower() for p in platforms
                                        if isinstance(p, str) and p.lower() in VALID_PUBLISHER_PLATFORMS]
    for key, target in (("creative_bodies", "body"), ("creative_titles", "title"), ("creative_descriptions", "description")):
        values = fields.get(key)
        if isinstance(values, list):
            fields[target] = next((v for v in values if isinstance(v, str) and v.strip()), None)
    if active_status in {"active", "inactive"}:
        fields["is_active"] = active_status == "active"
    # Drop a field even if an upstream error echoes the credential inside a nested structure.
    safe: dict[str, Any] = {k: v for k, v in fields.items()
                            if v is not None and token not in str(v) and "access_token=" not in str(v).lower()}
    if "library_id" not in safe or "page_id" not in safe:
        return None
    try:
        bounded_transparency(safe)
        return NormalizedAd(provider=PROVIDER, **safe, observed_at=observed_at.isoformat(),
                            field_sources=dict.fromkeys(safe, PROVIDER), data_sources=[PROVIDER])
    except (ValidationError, ValueError):
        return None
