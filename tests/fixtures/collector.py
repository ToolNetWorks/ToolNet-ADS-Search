from __future__ import annotations

from typing import Any

from backend.app.core.config import Settings
from backend.app.schemas.ads import NormalizedAd
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)


def make_collector_settings(**overrides: Any) -> Settings:
    config: dict[str, Any] = {
        "_env_file": None,
        "collector_enabled": True,
        "collector_live_requests_enabled": False,
        "collector_batch_size": 100,
        "collector_max_pages_per_job": 1,
        "collector_max_concurrent_jobs": 2,
        "collector_job_timeout": 30.0,
        "ads_api_base_url": "https://ads-api.test",
        "ads_api_internal_key": "offline-test-key",
        "ads_live_requests_enabled": False,
    }
    config.update(overrides)
    return Settings(**config)


def make_storable_policy(
    provider: str = "toolzerhub",
    *,
    allow_creative_urls: bool = True,
    retention_policy: str = "until_expiry",
    retention_period_days: int | None = 30,
    allowed_countries: frozenset[str] | None = None,
) -> SourceStoragePolicy:
    return SourceStoragePolicy(
        provider=provider,
        storage_right="storable",
        retention_policy=retention_policy,  # type: ignore[arg-type]
        retention_period_days=retention_period_days,
        permission_status="mock_verified",
        scope="offline_test_ingestion",
        permission_reference="mock-contract-06-2",
        policy_reference="mock-retention-v1",
        license_type="internal_test_only",
        terms_url="https://terms.example/ads-search?token=strip-me",
        allow_creative_urls=allow_creative_urls,
        allow_observations=True,
        allowed_countries=allowed_countries,
    )


def make_temporary_policy(provider: str = "toolzerhub") -> SourceStoragePolicy:
    return SourceStoragePolicy(
        provider=provider,
        storage_right="temporary_cache_only",
        retention_policy="temporary",
        permission_status="cache_only",
        scope="ephemeral_cache",
        policy_reference="mock-cache-only",
    )


def make_denied_policy(provider: str = "toolzerhub") -> SourceStoragePolicy:
    return SourceStoragePolicy(
        provider=provider,
        storage_right="denied",
        retention_policy="unknown",
        permission_status="denied",
        scope="none",
        policy_reference="mock-denied",
    )


def make_policy_registry(
    *policies: SourceStoragePolicy,
) -> SourcePolicyRegistry:
    if not policies:
        policies = (make_storable_policy(),)
    return SourcePolicyRegistry({policy.provider: policy for policy in policies})


def make_normalized_ad(
    library_id: str = "100001",
    *,
    provider: str = "toolzerhub",
    page_id: str | None = "200001",
    page_name: str | None = "Shop Thoi Trang VN",
    title: str | None = "Binh giu nhiet inox",
    body: str | None = "Giu nhiet 12 gio",
    description: str | None = "Mien phi van chuyen",
    cta_text: str | None = "Mua ngay",
    landing_url: str | None = "https://shop.brand.com.vn/product?utm_source=meta&token=secret",
    start_date: str | None = "2026-11-25",
    end_date: str | None = None,
    is_active: bool | None = True,
    platforms: list[str] | None = None,
    media: list[dict[str, Any]] | None = None,
    impressions: dict[str, int | None] | None = None,
    **extra: Any,
) -> NormalizedAd:
    payload: dict[str, Any] = {
        "provider": provider,
        "library_id": library_id,
        "page_id": page_id,
        "page_name": page_name,
        "page_url": (
            f"https://www.facebook.com/{page_id}/?ref=ad" if page_id else None
        ),
        "title": title,
        "body": body,
        "description": description,
        "cta_text": cta_text,
        "landing_url": landing_url,
        "start_date": start_date,
        "end_date": end_date,
        "is_active": is_active,
        "platforms": ["Facebook", "Instagram"] if platforms is None else platforms,
        "media": (
            [
                {
                    "type": "image",
                    "url": "https://cdn.example/public/creative.jpg?ref=1",
                    "thumbnail_url": "https://cdn.example/public/thumb.jpg",
                }
            ]
            if media is None
            else media
        ),
        "impressions": impressions,
    }
    payload.update(extra)
    return NormalizedAd.model_validate(payload)
