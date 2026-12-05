"""Map only documented ArchivedAd fields. Discard credential-bearing Graph URLs."""

import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

from pydantic import ValidationError

from backend.app.schemas.ads import VALID_PUBLISHER_PLATFORMS, NormalizedAd
from backend.app.utils.transparency_storage import bounded_transparency

PROVIDER = "meta_official"
# Meta reports the UK scope under the GB country code; only these scopes are documented.
_REGION_SCOPES = ("EU", "UK", "BR")
_SCOPE_ALIASES = {"GB": "UK"}
# Only these supplied cells belong to the EU scope; a non-GB country is not EU by default.
_EU_COUNTRY_CODES = frozenset({
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR",
    "HU", "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK",
    "SI", "ES", "SE",
})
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


def _reported_reach(value: object) -> int | None:
    if type(value) is not int or value < 0 or value > 999_999_999_999_999_999:
        return None
    return value


def _region_scope(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    scope = _SCOPE_ALIASES.get(code, code)
    return scope if scope in _REGION_SCOPES else None


def _location_totals(value: object) -> dict[str, int]:
    """Read the documented listKeyValue shape, keeping only named regional scopes."""
    if isinstance(value, dict):
        pairs = list(value.items())
    elif isinstance(value, list):
        pairs = [
            (item.get("key") or item.get("location") or item.get("scope") or item.get("country"),
             item.get("value") if "value" in item else item.get("reach", item.get("total_reach")))
            for item in value if isinstance(item, dict)
        ]
    else:
        return {}
    totals: dict[str, int] = {}
    for label, reach in pairs:
        scope, amount = _region_scope(label), _reported_reach(reach)
        if scope is None or amount is None:
            continue
        totals[scope] = amount
    return totals


def _region_cells(value: object, scope: str) -> list[dict[str, Any]] | None:
    """Keep each supplied cell in its own source country; GB cells belong to the UK scope."""
    if not isinstance(value, list):
        return None
    countries = {
        index: str(item.get("country", "")).strip().upper()
        for index, item in enumerate(value) if isinstance(item, dict)
    }
    if scope == "UK":
        cells = [value[index] for index, country in countries.items() if country in {"GB", "UK"}]
    elif scope == "EU":
        cells = [value[index] for index, country in countries.items() if country in _EU_COUNTRY_CODES]
    else:
        cells = [value[index] for index, country in countries.items() if country == scope]
    return cells or None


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
    # eu_total_reach is the authoritative EU total; it replaces the EU entry in
    # total_reach_by_location so the same reach is never counted twice.
    locations = _location_totals(fields.get("total_reach_by_location"))
    if fields.get("eu_total_reach") is not None:
        locations["EU"] = fields["eu_total_reach"]
    if locations:
        breakdown = fields.get("age_country_gender_reach_breakdown")
        fields["total_reach_by_location"] = [
            {"location": scope, "reach": locations[scope]}
            for scope in _REGION_SCOPES if scope in locations
        ]
        if "UK" in locations:
            fields["uk_total_reach"] = locations["UK"]
        fields["regional_audience"] = [
            {"scope": scope, "total_reach": locations[scope]} |
            ({"age_country_gender_reach_breakdown": cells} if (cells := _region_cells(breakdown, scope)) else {})
            for scope in _REGION_SCOPES if scope in locations
        ]
        fields["audience_delivery_scope"] = "EU" if "EU" in locations else fields["regional_audience"][0]["scope"]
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
