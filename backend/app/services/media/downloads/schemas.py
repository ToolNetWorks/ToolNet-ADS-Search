"""Domain schemas for ultra-lightweight ADS media download (TASK 04.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.schemas.media_download import (
    MediaDeliveryMethod,
    MediaDownloadAssetKind,
    MediaUrlClassification,
)
from backend.app.services.media.sources.exceptions import VideoSourceContractError
from backend.app.services.media.sources.security import canonical_hostname


class CdnHostGrant(BaseModel):
    """Trusted backend grant governing allowed CDN direct downloads and 302 redirects."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    allowed_media_hosts: frozenset[str]
    allows_media_download: bool = False
    supports_direct_cdn_download: bool = True
    supports_http_302_redirect: bool = True
    supports_url_refresh: bool = False
    contract_reference: str = Field(min_length=1, max_length=255)
    permission_reference: str = Field(min_length=1, max_length=255)

    @field_validator("allowed_media_hosts")
    @classmethod
    def validate_hosts(cls, hosts: frozenset[str]) -> frozenset[str]:
        if not hosts or len(hosts) > 64:
            raise VideoSourceContractError()
        normalized: set[str] = set()
        for host in hosts:
            canonical = canonical_hostname(host)
            normalized.add(canonical)
        return frozenset(normalized)


class MediaCandidateDescriptor(BaseModel):
    """Classified creative media candidate with capability & expiration assessment."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate_index: int = Field(ge=0)
    asset_kind: MediaDownloadAssetKind
    classification: MediaUrlClassification
    quality_label: Literal["hd", "original", "sd", "thumbnail", "unknown"]
    quality_rank: int = Field(ge=0, le=10)
    media_host: str | None = None
    expires_at: datetime | None = None
    is_expired: bool = False
    downloadable: bool = False
    unavailable_reason_code: str | None = None
    unavailable_reason: str | None = None
    safe_filename: str | None = None
    supported_delivery_methods: tuple[MediaDeliveryMethod, ...] = ()


class AdDownloadCapabilities(BaseModel):
    """TASK 17 UI contract for ADS Card, ADS Detail, and Favorites download actions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str
    library_id: str
    has_video_download: bool
    has_image_download: bool
    has_thumbnail_download: bool
    can_copy_library_id: bool = True
    can_find_similar_ads: bool = True
    can_analyze_ad: bool = True
    can_save_ad: bool = True
    ui_states: tuple[str, ...] = (
        "idle",
        "authorizing",
        "redirecting_or_downloading",
        "completed_request",
        "unavailable",
        "failed",
    )
    candidates: tuple[MediaCandidateDescriptor, ...] = ()
    unavailable_reasons: tuple[str, ...] = ()


class MediaDownloadRequest(BaseModel):
    """Customer download authorization request across supported UI surfaces."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_surface: Literal["ad_card", "ad_detail", "favorites", "search_result"] = (
        "ad_detail"
    )
    delivery_method: MediaDeliveryMethod
    asset_kind: MediaDownloadAssetKind | Literal["best"] = "best"
    creative_index: int | None = Field(default=None, ge=0, le=100)
    declared_size_bytes: int | None = Field(default=None, ge=1, le=1_073_741_824)
    include_thumbnail_fallback: bool = False


class MediaDownloadResolution(BaseModel):
    """Ultra-lightweight direct CDN or HTTP 302 redirect result (zero VPS proxy bytes)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: UUID
    delivery_method: MediaDeliveryMethod
    http_status: Literal[200, 302]
    target_url: str = Field(repr=False)
    target_host: str
    safe_filename: str = Field(pattern=r"^[A-Za-z0-9._-]+$")
    asset_kind: MediaDownloadAssetKind
    quality_label: Literal["hd", "original", "sd", "thumbnail", "unknown"]
    provider: str
    library_id: str
    creative_index: int = Field(ge=0)
    used_refresh: bool = False
    gateway_requests_made: int = Field(default=0, ge=0)
    quota_counted: bool = False
    quota_remaining: int | None = Field(default=None, ge=0)
    preserves_original_quality: Literal[True] = True
    watermark_applied: Literal[False] = False
    vps_proxy_used: Literal[False] = False
    delivery_tracking_note: str = (
        "Backend verified rights/quota and issued direct CDN target or HTTP 302 redirect "
        "without proxying media; actual CDN transfer completion occurs directly on client."
    )

    def build_http_302_headers(self) -> dict[str, str]:
        """Return safe Location and anti-cache/referrer headers for HTTP 302 Redirect."""
        if self.delivery_method != "HTTP_302_REDIRECT":
            return {}
        return {
            "Location": self.target_url,
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-ToolNet-Delivery-Method": self.delivery_method,
            "X-ToolNet-Safe-Filename": self.safe_filename,
        }
