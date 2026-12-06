"""Translate Crawl Ads summaries/documents without importing crawler code."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from backend.app.core.exceptions import ProviderResponseError
from backend.app.providers.crawl_ads.client import PROVIDER
from backend.app.schemas.ads import VALID_PUBLISHER_PLATFORMS, NormalizedAd
from backend.app.utils.url_safety import (
    cdn_media_url_for_storage,
    is_approved_cdn_media_url,
    public_url_for_storage,
)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _url(value: Any) -> str | None:
    text = _text(value)
    if text is None:
        return None
    try:
        if any(key.casefold() in {"access_token", "api_key", "apikey", "authorization", "password", "token", "secret"}
               for key, _ in parse_qsl(urlsplit(text).query)):
            return None
        return cdn_media_url_for_storage(text) if is_approved_cdn_media_url(text) else public_url_for_storage(text)
    except ValueError:
        return None


def _clean(value: Any, secret: str) -> Any:
    if isinstance(value, str):
        if secret and secret in value:
            return None
        if value.lower().startswith(("http:", "https:")):
            return _url(value)
        return value
    if isinstance(value, list):
        return [clean for item in value if (clean := _clean(item, secret)) is not None]
    if isinstance(value, dict):
        return {key: _clean(item, secret) for key, item in value.items() if not secret or secret not in key}
    return value


def _media(content: dict[str, Any], *, normalized: bool) -> list[dict[str, Any]]:
    media: dict[str, dict[str, Any]] = {}
    images = _list(content.get("images"))
    videos = _list(content.get("videos"))
    for card in _list(content.get("cards")):
        if not isinstance(card, dict):
            continue
        images.append(card.get("image") if normalized else card)
        videos.append(card.get("video") if normalized else card)
    for item in images:
        entry = _dict(item)
        url = _url(entry.get("original_url") or entry.get("resized_url") if normalized
                   else entry.get("original_image_url") or entry.get("resized_image_url"))
        if url:
            media[url] = {"type": "image", "url": url}
    for item in videos:
        entry = _dict(item)
        url = _url(entry.get("hd_url") or entry.get("sd_url") if normalized
                   else entry.get("video_hd_url") or entry.get("video_sd_url"))
        thumbnail = _url(entry.get("preview_image_url") if normalized else entry.get("video_preview_image_url"))
        if url:
            media[url] = {"type": "video", "url": url, "thumbnail_url": thumbnail}
    return list(media.values())


def _variant(card: dict[str, Any], *, normalized: bool) -> dict[str, Any]:
    content = _dict(card.get("content")) or card
    media_content = {**content, "images": _list(content.get("images")) or [content.get("image") or content],
                     "videos": _list(content.get("videos")) or [content.get("video") or content]}
    return {"library_id": card.get("library_id"), "title": _text(content.get("title")),
            "body": _text(_dict(content.get("body")).get("text")) or _text(content.get("body")),
            "description": _text(content.get("link_description")), "cta_text": _text(content.get("cta_text")),
            "cta_type": _text(content.get("cta_type")), "landing_url": _url(content.get("link_url")),
            "media": _media(media_content, normalized=normalized)}


def _regional(block: dict[str, Any], scope: str) -> dict[str, Any]:
    ages = _dict(block.get("target_ages"))
    locations = _list(block.get("target_locations"))
    return {"scope": scope, "total_reach": block.get("total_reach"),
            "target_ages": [ages["label"]] if _text(ages.get("label")) else None,
            "target_age_min": ages.get("min"), "target_age_max": ages.get("max"),
            "target_gender": block.get("target_gender"),
            "target_locations": [item for item in locations if _dict(item).get("excluded") is not True],
            "excluded_locations": [item for item in locations if _dict(item).get("excluded") is True],
            "age_country_gender_reach_breakdown": block.get("age_country_gender_reach_breakdown"),
            "reach_by_country": block.get("reach_by_country"), "reach_by_age": block.get("reach_by_age"),
            "reach_by_gender": block.get("reach_by_gender")}


def normalize_ad(payload: dict[str, Any], *, collected_at: str | None = None, secret: str = "") -> NormalizedAd:
    payload = _clean(payload, secret)
    document = "association" in payload
    if document and payload.get("association") not in {"verified_id", "ad_details_only"}:
        raise ProviderResponseError()
    record = _dict(payload.get("ad")) if document else payload
    identity = payload.get("library_id")
    if not isinstance(identity, str) or not identity.isascii() or not identity.isdigit():
        raise ProviderResponseError()
    if document and record.get("library_id") not in (None, identity):
        raise ProviderResponseError()
    creative = _dict(payload.get("creative"))
    snapshot = _dict(creative.get("snapshot")) if document else _dict(record.get("snapshot"))
    content = _dict(creative.get("content")) or snapshot
    page = _dict(record.get("page"))
    page_id = page.get("id") or record.get("page_id") or snapshot.get("page_id")
    if page_id is not None and (not isinstance(page_id, str) or not page_id.isascii() or not page_id.isdigit()):
        raise ProviderResponseError()
    group = _dict(creative.get("group"))
    media = _media(snapshot, normalized=document)
    if document:
        media = list({item["url"]: item for item in [*media, *_media(creative, normalized=True)]}.values())
    cards = _list(creative.get("variants")) if document else _list(snapshot.get("cards"))
    variants = [_variant(card, normalized=document) for card in cards if isinstance(card, dict)]
    for version in _list(group.get("versions")):
        if isinstance(version, dict):
            variants.append(_variant(version, normalized=True))
    variants = [item for item in variants if any(item.get(key) for key in ("title", "body", "media"))]
    cta = _dict(creative.get("cta"))
    platforms = record.get("publisher_platforms") or creative.get("publisher_platforms")
    at = payload.get("collected_at") or collected_at
    if not isinstance(at, str):
        raise ProviderResponseError()
    try:
        stamp = datetime.fromisoformat(at)
        if stamp.tzinfo is None:
            raise ValueError()
    except ValueError:
        raise ProviderResponseError() from None
    impression_display = record.get("impressions_with_index")
    if isinstance(impression_display, dict):
        impression_display = impression_display.get("impressions_text")
    fields: dict[str, Any] = {
        "provider": PROVIDER, "library_id": identity, "page_id": page_id,
        "page_name": page.get("name") or record.get("page_name") or snapshot.get("page_name"),
        "page_url": _url(page.get("profile_uri") or snapshot.get("page_profile_uri")),
        "page_avatar_url": _url(page.get("profile_picture_url") or snapshot.get("page_profile_picture_url")),
        "page_likes": page.get("likes") if page.get("likes") is not None else snapshot.get("page_like_count"),
        "page_categories": [page["category"]] if _text(page.get("category")) else None,
        "body": _text(content.get("body")) or _text(_dict(content.get("body")).get("text")),
        "title": _text(content.get("title")), "description": _text(content.get("link_description")),
        "cta_text": _text(cta.get("text")) or _text(snapshot.get("cta_text")),
        "cta_type": _text(cta.get("type")) or _text(snapshot.get("cta_type")),
        "landing_url": _url(content.get("destination_url") or content.get("link_url")),
        "display_format": content.get("display_format"),
        "start_date": record.get("started_at"), "end_date": record.get("ended_at"),
        "is_active": record.get("is_active"), "publisher_platforms": sorted({p.lower() for p in _list(platforms)
            if isinstance(p, str) and p.lower() in VALID_PUBLISHER_PLATFORMS}),
        "media": media, "images": [m["url"] for m in media if m["type"] == "image"] or None,
        "videos": [m["url"] for m in media if m["type"] == "video"] or None,
        "thumbnails": list(dict.fromkeys(m["thumbnail_url"] for m in media if m.get("thumbnail_url"))) or None,
        "collation_id": group.get("id") or record.get("collation_id"),
        "collation_count": group.get("ad_count") if group.get("ad_count") is not None else record.get("collation_count"),
        "creative_variants": variants or None, "grouped_ad_ids": group.get("related_library_ids") or None,
        "currency": record.get("currency"), "spend": record.get("spend"),
        "spend_text": record.get("spend_text"),
        "impressions_text": _text(impression_display),
        "impressions_min": record.get("impressions_min"),
        "impressions_max": record.get("impressions_max"),
        "estimated_audience_size": record.get("reach_estimate"),
        "budget": record.get("budget"),
        "daily_budget": record.get("daily_budget"),
        "lifetime_budget": record.get("lifetime_budget"),
        "budget_currency": record.get("budget_currency"),
        "current_week_spend": record.get("current_week_spend"),
        "spend_scope": record.get("spend_scope"),
        "spend_currency": record.get("spend_currency"),
        "measurement_period": record.get("measurement_period"),
        "video_views": record.get("video_views"),
        "video_play_count": record.get("video_play_count"),
        "reaction_count": record.get("reaction_count"),
        "comment_count": record.get("comment_count"),
        "share_count": record.get("share_count"),
        "engagement_count": record.get("engagement_count"),
        "clicks": record.get("clicks"),
        "link_clicks": record.get("link_clicks"),
        "cpm": record.get("cpm"),
        "cpc": record.get("cpc"),
        "ctr": record.get("ctr"),
        "frequency": record.get("frequency"),
        "post_id": record.get("post_id"),
        "video_id": record.get("video_id"),
        "ad_delivery_start_time": record.get("ad_delivery_start_time"),
        "ad_delivery_stop_time": record.get("ad_delivery_stop_time"),
        "paid_impressions": record.get("paid_impressions"),
        "global_reach": record.get("global_reach"),
        "vn_reach": record.get("vn_reach"),
        "field_provenance": record.get("field_provenance"),
        "active_duration_seconds": record.get("active_duration_seconds"),
        "running_days": record.get("running_days"),
        "observed_at": at,
    }
    transparency = _dict(payload.get("transparency"))
    regions = [_regional(block, scope) for key, scope in (("eu", "EU"), ("uk", "UK"))
               if (block := _dict(transparency.get(key))).get("available") is True]
    if regions:
        fields["regional_audience"] = regions
        for region in regions:
            fields["eu_total_reach" if region["scope"] == "EU" else "uk_total_reach"] = region["total_reach"]
        primary = next((region for region in regions if region["scope"] == "EU"), regions[0])
        fields.update({key: value for key, value in primary.items() if key not in {"scope", "total_reach"}})
        fields["audience_delivery_scope"] = primary["scope"]
    payer = _dict(payload.get("payer_beneficiary"))
    fields.update(beneficiary_payers=payer.get("pairs"), beneficiaries=payer.get("beneficiaries"), payers=payer.get("payers"))
    # Only known normalized fields leave this boundary. No arbitrary raw payload,
    # source URL, API key, provider error message or provider-supplied analytics.
    ad = NormalizedAd.model_validate({key: value for key, value in fields.items() if value is not None})
    supplied = {key for key, value in ad.model_dump().items() if value is not None and value not in ([], {})
                and key not in {"provider", "observed_at"}}
    return ad.model_copy(update={"data_sources": [PROVIDER], "field_sources": dict.fromkeys(supplied, PROVIDER),
        "field_provenance": {key: {"observed_at": at} for key in supplied},
        "media_sources": {url: PROVIDER for item in media for url in (item["url"], item.get("thumbnail_url")) if url}})
