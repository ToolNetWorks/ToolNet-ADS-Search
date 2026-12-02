from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings
from backend.app.services.collector.deduplication import (
    normalize_product_domain,
    prepare_batch,
)
from backend.app.services.collector.exceptions import SourceStorageDeniedError
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
    configured_source_policies,
)
from tests.fixtures.collector import (
    make_denied_policy,
    make_normalized_ad,
    make_storable_policy,
    make_temporary_policy,
)


def test_collector_settings_default_disabled_and_bounded():
    settings = Settings(_env_file=None)
    assert settings.collector_enabled is False
    assert settings.collector_live_requests_enabled is False
    assert settings.collector_batch_size == 100
    assert settings.collector_max_pages_per_job == 1
    assert settings.collector_max_concurrent_jobs == 1
    assert settings.collector_job_timeout == 180

    with pytest.raises(ValidationError):
        Settings(_env_file=None, collector_batch_size=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, collector_batch_size=501)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, collector_max_pages_per_job=10)


def test_source_policy_fails_closed_by_default_and_distinguishes_rights():
    default_registry = SourcePolicyRegistry()
    with pytest.raises(SourceStorageDeniedError) as denied_err:
        default_registry.require_storable("toolzerhub")
    assert denied_err.value.reason == "denied"

    temp_registry = SourcePolicyRegistry(
        {"toolzerhub": make_temporary_policy("toolzerhub")}
    )
    with pytest.raises(SourceStorageDeniedError) as temp_err:
        temp_registry.require_storable("toolzerhub")
    assert temp_err.value.reason == "temporary_cache_only"

    explicit_denied = SourcePolicyRegistry(
        {"toolzerhub": make_denied_policy("toolzerhub")}
    )
    with pytest.raises(SourceStorageDeniedError):
        explicit_denied.require_storable("toolzerhub")

    storable = make_storable_policy("toolzerhub", allowed_countries=frozenset({"VN"}))
    storable_registry = SourcePolicyRegistry({"toolzerhub": storable})
    assert (
        storable_registry.require_storable("toolzerhub", country_code="VN") == storable
    )
    with pytest.raises(SourceStorageDeniedError) as scope_err:
        storable_registry.require_storable("toolzerhub", country_code="US")
    assert scope_err.value.reason == "country_out_of_scope"


def test_runtime_source_grants_load_only_operator_verified_records():
    assert not configured_source_policies(Settings(_env_file=None)).storable_providers()
    policy = make_storable_policy("toolzerhub")
    settings = Settings(
        _env_file=None,
        collector_source_policies_json=f"[{policy.model_dump_json()}]",
    )
    assert configured_source_policies(settings).storable_providers() == {"toolzerhub"}
    with pytest.raises(ValidationError):
        Settings(_env_file=None, collector_source_policies_json="not-json")


def test_source_policy_prepares_retention_metadata_without_unverified_claims():
    now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    policy = make_storable_policy("toolzerhub", retention_period_days=30)
    status, retention, expires_at, metadata = (
        SourcePolicyRegistry.build_provenance_fields(policy, reference_time=now)
    )
    assert status == "mock_verified"
    assert retention == "until_expiry"
    assert expires_at is not None
    assert (expires_at - now).days == 30
    assert metadata["terms_url"] == "https://terms.example/ads-search"
    assert "token=" not in str(metadata)

    with pytest.raises(ValidationError):
        SourceStoragePolicy(
            provider="toolzerhub",
            storage_right="storable",
            retention_policy="allowed",
            permission_status="unverified",
            permission_reference="ref",
        )


@pytest.mark.parametrize(
    ("landing_url", "expected"),
    [
        ("https://shop.brand.com.vn/item", ("shop.brand.com.vn", "brand.com.vn")),
        ("https://example.com/landing", ("example.com", "example.com")),
        ("https://www.facebook.com/l.php?u=https://evil.test", None),
        ("https://l.instagram.com/?u=https://shop.test", None),
        ("https://bit.ly/3abc", None),
        ("https://t.co/xyz", None),
        ("https://127.0.0.1/admin", None),
        ("https://track.example.com/click", None),
    ],
)
def test_domain_normalization_excludes_social_and_tracking_redirects(
    landing_url, expected
):
    assert normalize_product_domain(landing_url) == expected


def test_prepare_batch_deduplicates_sanitizes_media_and_marks_invalid_records():
    now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    policy = make_storable_policy("toolzerhub")
    valid_ad = make_normalized_ad(
        "10001",
        is_active=None,
        media=[
            {
                "type": "video",
                "url": "https://video.fbcdn.net/v/t42/clip.mp4?oe=secret&efg=abc",
                "thumbnail_url": "https://scontent.fbcdn.net/thumb.jpg?oh=secret",
            },
            {
                "type": "image",
                "url": "data:image/png;base64,iVBORw0KGgo=",
            },
            {
                "type": "image",
                "url": "https://assets.brand.example/hero.jpg?utm=1",
                "thumbnail_url": "https://assets.brand.example/thumb.jpg?ref=2",
            },
        ],
    )
    duplicate_ad = make_normalized_ad(
        "10001",
        is_active=None,
        title="Duplicate with newer detail",
        media=[item.model_dump() for item in valid_ad.media],
    )
    invalid_dates = {
        "provider": "toolzerhub",
        "library_id": "10002",
        "start_date": "2026-12-05",
        "end_date": "2026-12-01",
    }
    invalid_blank_id = {
        "provider": "toolzerhub",
        "library_id": "   ",
    }

    batch = prepare_batch(
        [valid_ad, invalid_dates, duplicate_ad, invalid_blank_id],
        provider="toolzerhub",
        platform="meta",
        operation="ingest_ads",
        policy=policy,
        default_country_code="ALL",
        cache_state="miss",
        response_received_at=now,
        source_observed_at=None,
    )

    assert batch.records_received == 4
    assert len(batch.ads) == 1
    assert batch.ads[0].status == "unknown"  # Unknown is never coerced to inactive.
    assert batch.ads[0].country_code is None  # "ALL" is not stored as 2-letter code.
    assert batch.invalid_count == 2
    assert batch.duplicate_count == 1
    assert [item.reason for item in batch.skipped_records] == [
        "invalid_date_range",
        "duplicate_in_batch",
        "invalid_library_id",
    ]
    assert len(batch.creatives) == 3
    by_type = {(cr.media_type, cr.media_url_kind): cr for cr in batch.creatives}
    assert by_type[("video", "temporary")].media_url is None
    assert by_type[("video", "temporary")].thumbnail_url is None
    assert by_type[("image", "unknown")].media_url is None
    assert (
        by_type[("image", "public")].media_url
        == "https://assets.brand.example/hero.jpg"
    )
    assert by_type[("image", "public")].perceptual_hash is None
    assert batch.fanpages[0].followers is None
    assert batch.fanpages[0].likes is None


def test_collector_stores_signed_cdn_media_when_policy_enables_cdn_urls():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    policy = make_storable_policy(allow_creative_urls=True).model_copy(
        update={"allow_cdn_media_urls": True}
    )
    signed_video = "https://video.fpoa23-1.fna.fbcdn.net/v/t42.1790-2/123.mp4?oe=69310000&oh=abc"
    signed_thumb = "https://scontent.fpoa23-1.fna.fbcdn.net/v/t39.35426-6/123.jpg?oe=69310000&_nc_ohc=xyz"
    blocked_cred = "https://scontent.fpoa23-1.fna.fbcdn.net/v/456.jpg?access_token=secret&oe=69310000"
    ad = make_normalized_ad(
        "20001",
        media=[
            {"type": "video", "url": signed_video, "thumbnail_url": signed_thumb},
            {"type": "image", "url": blocked_cred},
        ],
    )
    batch = prepare_batch(
        [ad],
        provider="toolzerhub",
        platform="meta",
        operation="ingest_ads",
        policy=policy,
        default_country_code="VN",
        cache_state="miss",
        response_received_at=now,
        source_observed_at=None,
    )
    assert len(batch.creatives) == 2
    vid_cr = batch.creatives[0]
    assert vid_cr.media_url_kind == "cdn_signed"
    assert vid_cr.media_url == signed_video
    assert vid_cr.thumbnail_url == signed_thumb
    blocked_cr = batch.creatives[1]
    assert blocked_cr.media_url is None
    assert blocked_cr.media_url_kind == "temporary"


def test_display_permission_is_independent_from_durable_storage():
    policy = SourceStoragePolicy(
        provider="meta_official",
        storage_right="denied",
        permission_status="verified",
        permission_reference="verified-display-only",
        allow_display=True,
    )
    assert policy.allow_display
    registry = SourcePolicyRegistry({"meta_official": policy})
    assert registry.displayable_providers() == {"meta_official"}
    assert not registry.storable_providers()
    with pytest.raises(SourceStorageDeniedError):
        registry.require_storable("meta_official")
    with pytest.raises(ValidationError):
        SourceStoragePolicy(provider="meta_official", allow_display=True)
