import json
import socket
from datetime import UTC, datetime
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    """All tests fail closed if a real socket is attempted, even with credentials."""
    from backend.app.core.config import get_settings

    def blocked(*args, **kwargs):
        raise AssertionError("Real network access is forbidden in offline tests")

    monkeypatch.setenv("ADS_LIVE_REQUESTS_ENABLED", "false")
    monkeypatch.setenv("VISION_LIVE_REQUESTS_ENABLED", "false")
    monkeypatch.setenv("VIDEO_URL_ENABLED", "false")
    monkeypatch.setenv("VIDEO_SOURCE_LIVE_REQUESTS_ENABLED", "false")
    get_settings.cache_clear()
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    yield
    get_settings.cache_clear()


@pytest.fixture
def csrf_write_headers(monkeypatch):
    """Deterministic browser-origin + double-submit CSRF headers for write routes."""
    from backend.app.core.config import get_settings

    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000")
    get_settings.cache_clear()
    csrf_token = "valid-offline-csrf-test-value"
    return {
        "Origin": "http://localhost:3000",
        "X-CSRF-Token": csrf_token,
        "Cookie": f"__Host-toolnet-customer-csrf={csrf_token}",
    }


@pytest.fixture
def raw_ads():
    path = Path(__file__).resolve().parents[1] / "data" / "raw" / "test_ads.json"
    return json.loads(path.read_text(encoding="utf-8"))["data"]["items"]


@pytest.fixture
def normalized_ads(raw_ads):
    """Build mocked normalized Gateway responses from the saved provider fixture.

    This is test data preparation, never a production provider normalizer.
    No media URL is fetched, and impression indexes are not impression counts.
    """
    normalized = []
    for raw in raw_ads:
        snapshot = raw.get("snapshot") or {}
        media = []
        for item in [
            *snapshot.get("images", []),
            *snapshot.get("videos", []),
            *snapshot.get("cards", []),
        ]:
            image = item.get("original_image_url") or item.get("resized_image_url")
            video = item.get("video_hd_url") or item.get("video_sd_url")
            if image:
                media.append({"type": "image", "url": image, "thumbnail_url": None})
            if video:
                media.append(
                    {
                        "type": "video",
                        "url": video,
                        "thumbnail_url": item.get("video_preview_image_url"),
                    }
                )
        normalized.append(
            {
                "provider": "toolzerhub",
                "library_id": raw["ad_archive_id"],
                "page_id": raw["page_id"],
                "page_name": raw.get("page_name"),
                "page_url": snapshot.get("page_profile_uri"),
                "title": snapshot.get("title"),
                "body": (snapshot.get("body") or {}).get("text"),
                "description": snapshot.get("link_description"),
                "cta_text": snapshot.get("cta_text"),
                "start_date": (
                    datetime.fromtimestamp(raw["start_date"], UTC).isoformat()
                    if raw.get("start_date")
                    else None
                ),
                "end_date": (
                    datetime.fromtimestamp(raw["end_date"], UTC).isoformat()
                    if raw.get("end_date")
                    else None
                ),
                "is_active": raw.get("is_active"),
                # New field names matching ADS API contract
                "publisher_platforms": [
                    platform.lower() for platform in raw.get("publisher_platform", [])
                ],
                "messaging_destinations": [
                    dest.lower() for dest in raw.get("messaging_destination", [])
                ],
                "message_destination_app": (
                    raw.get("messaging_destination", [None])[0].lower()
                    if raw.get("messaging_destination")
                    else None
                ),
                "media": media,
                "landing_url": snapshot.get("link_url"),
                "impressions": None,
                # AdTransparency fields (new)
                "active_duration_seconds": None,
                "ad_variant_count": None,
                "spend_min": None,
                "spend_max": None,
                "currency": None,
                "total_reach": None,
                "estimated_audience_size_min": None,
                "estimated_audience_size_max": None,
                "collation_count": None,
                "historical_snapshots": None,
                "has_multiple_versions": None,
                "creative_variants": None,
                "grouped_ad_ids": None,
                "target_ages": None,
                "target_age_min": None,
                "target_age_max": None,
                "target_gender": None,
                "target_locations": None,
                "excluded_locations": None,
                "eu_total_reach": None,
                "global_reach": None,
                "total_reach_by_location": None,
                "age_country_gender_reach_breakdown": None,
                "eu_demographics": None,
                "reach_by_age": None,
                "reach_by_gender": None,
                "beneficiary_payers": None,
                "advertiser_information": None,
                "eu_transparency": None,
                "paid_for_by": None,
                "observed_at": None,
                "field_sources": {},
            }
        )
    return normalized
