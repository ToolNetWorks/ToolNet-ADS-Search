"""Ultra-lightweight ADS media download service (DIRECT_CDN_DOWNLOAD & HTTP_302_REDIRECT)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import uuid4

from backend.app.core.config import Settings, get_settings
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.media_download import (
    MediaDownloadActorContext,
    MediaDownloadAssetKind,
    MediaDownloadLedgerProtocol,
    MediaDownloadRequestRecord,
)
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.media.downloads.classifier import (
    ClassifiedMediaAsset,
    collect_ad_media_assets,
)
from backend.app.services.media.downloads.exceptions import (
    MediaDownloadEntitlementError,
    MediaDownloadSizeLimitError,
    MediaDownloadUnavailableError,
    MediaDownloadValidationError,
)
from backend.app.services.media.downloads.ledger import InMemoryMediaDownloadLedger
from backend.app.services.media.downloads.schemas import (
    AdDownloadCapabilities,
    CdnHostGrant,
    MediaCandidateDescriptor,
    MediaDownloadRequest,
    MediaDownloadResolution,
)

RefreshAdMediaCallback = Callable[
    [NormalizedAd, MediaDownloadRequest], Awaitable[NormalizedAd | None]
]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _host_matches_grant(host: str, allowed_hosts: frozenset[str]) -> bool:
    normalized = host.strip().casefold().rstrip(".")
    return any(
        normalized == allowed or normalized.endswith(f".{allowed}")
        for allowed in allowed_hosts
    )


class AdMediaDownloadService:
    """Authorize ultra-lightweight CDN downloads and HTTP 302 redirects without VPS proxying.

    Only `DIRECT_CDN_DOWNLOAD` and `HTTP_302_REDIRECT` are supported. Never uses
    streaming proxies, FFmpeg, transcoding, temp files, Neon/R2 blob storage,
    background workers, or AI calls.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        cdn_grants: Mapping[str, CdnHostGrant] | None = None,
        ledger: MediaDownloadLedgerProtocol | None = None,
        refresh_callback: RefreshAdMediaCallback | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._cdn_grants: dict[str, CdnHostGrant] = {}
        if cdn_grants:
            for key, grant in cdn_grants.items():
                normalized = key.strip().casefold()
                if normalized != grant.provider:
                    raise MediaDownloadValidationError()
                self._cdn_grants[normalized] = grant
        self.ledger: MediaDownloadLedgerProtocol = ledger or InMemoryMediaDownloadLedger()
        self.refresh_callback = refresh_callback
        self._clock = clock or _utc_now

    def inspect_ad_capabilities(
        self,
        ad: NormalizedAd,
        *,
        actor: MediaDownloadActorContext | None = None,
        country_code: str | None = None,
        retention_expires_at: datetime | None = None,
    ) -> AdDownloadCapabilities:
        """Build TASK 17 UI button capabilities and explicit reasons without IO."""
        now = self._clock().astimezone(UTC)
        policy_reason = self._check_source_policy_reason(
            ad.provider,
            country_code=country_code,
            retention_expires_at=retention_expires_at,
            now=now,
        )
        grant = self._cdn_grants.get(ad.provider.strip().casefold())
        assets = collect_ad_media_assets(ad, now=now)

        descriptors: list[MediaCandidateDescriptor] = []
        unavailable_reasons: list[str] = []
        if policy_reason is not None:
            unavailable_reasons.append(policy_reason[1])

        has_video = False
        has_image = False
        has_thumb = False

        for asset in assets:
            reason_code, reason_text, methods = self._evaluate_candidate_availability(
                asset=asset,
                policy_reason=policy_reason,
                grant=grant,
                actor=actor,
            )
            downloadable = reason_code is None and bool(methods)
            if downloadable:
                if asset.asset_kind == "video":
                    has_video = True
                elif asset.asset_kind == "image":
                    has_image = True
                elif asset.asset_kind == "thumbnail":
                    has_thumb = True
            elif reason_text and reason_text not in unavailable_reasons:
                unavailable_reasons.append(reason_text)

            quality_label = cast(
                Literal["hd", "original", "sd", "thumbnail", "unknown"],
                asset.quality_label,
            )
            descriptors.append(
                MediaCandidateDescriptor(
                    candidate_index=asset.candidate_index,
                    asset_kind=asset.asset_kind,
                    classification=asset.classification,
                    quality_label=quality_label,
                    quality_rank=asset.quality_rank,
                    media_host=asset.host,
                    expires_at=asset.expires_at,
                    is_expired=asset.is_expired,
                    downloadable=downloadable,
                    unavailable_reason_code=reason_code,
                    unavailable_reason=reason_text,
                    safe_filename=asset.safe_filename,
                    supported_delivery_methods=methods,
                )
            )

        if not descriptors and not unavailable_reasons:
            unavailable_reasons.append(
                "Advertisement does not provide a downloadable direct video or image URL."
            )

        return AdDownloadCapabilities(
            provider=ad.provider,
            library_id=ad.library_id,
            has_video_download=has_video,
            has_image_download=has_image,
            has_thumbnail_download=has_thumb,
            candidates=tuple(descriptors),
            unavailable_reasons=tuple(unavailable_reasons),
        )

    async def resolve_download(
        self,
        ad: NormalizedAd,
        request: MediaDownloadRequest,
        *,
        actor: MediaDownloadActorContext,
        country_code: str | None = None,
        retention_expires_at: datetime | None = None,
        live_refresh_permitted: bool = False,
    ) -> MediaDownloadResolution:
        """Verify rights, CDN host grant, limits, and issue Direct CDN or HTTP 302 Redirect."""
        if request.delivery_method not in {"DIRECT_CDN_DOWNLOAD", "HTTP_302_REDIRECT"}:
            raise MediaDownloadValidationError()

        now = self._clock().astimezone(UTC)
        policy_reason = self._check_source_policy_reason(
            ad.provider,
            country_code=country_code,
            retention_expires_at=retention_expires_at,
            now=now,
        )
        if policy_reason is not None:
            await self.ledger.record_pre_auth_rejection(
                reason_code=policy_reason[0], provider=ad.provider, recorded_at=now
            )
            raise MediaDownloadUnavailableError(policy_reason[0], policy_reason[1])

        grant = self._cdn_grants.get(ad.provider.strip().casefold())
        if grant is None or not grant.allows_media_download:
            reason_code = "CDN_DIRECT_OR_REDIRECT_UNSUPPORTED"
            await self.ledger.record_pre_auth_rejection(
                reason_code=reason_code, provider=ad.provider, recorded_at=now
            )
            raise MediaDownloadUnavailableError(
                reason_code,
                "Source provider does not have an approved CDN direct-download or redirect grant.",
            )
        if (
            request.delivery_method == "DIRECT_CDN_DOWNLOAD"
            and not grant.supports_direct_cdn_download
        ) or (
            request.delivery_method == "HTTP_302_REDIRECT"
            and not grant.supports_http_302_redirect
        ):
            reason_code = "CDN_DIRECT_OR_REDIRECT_UNSUPPORTED"
            await self.ledger.record_pre_auth_rejection(
                reason_code=reason_code, provider=ad.provider, recorded_at=now
            )
            raise MediaDownloadUnavailableError(
                reason_code,
                f"CDN does not support {request.delivery_method}; proxy fallback is disabled.",
            )

        selected = self._select_candidate(ad, request, now=now)
        used_refresh = False
        gateway_requests_made = 0

        if selected.unsafe_reason_code is not None:
            await self.ledger.record_pre_auth_rejection(
                reason_code=selected.unsafe_reason_code,
                provider=ad.provider,
                recorded_at=now,
            )
            raise MediaDownloadUnavailableError(
                selected.unsafe_reason_code,
                selected.unsafe_reason or "Media URL cannot be downloaded directly.",
            )

        if selected.host is None or not _host_matches_grant(
            selected.host, grant.allowed_media_hosts
        ):
            reason_code = "CDN_HOST_NOT_ALLOWED"
            await self.ledger.record_pre_auth_rejection(
                reason_code=reason_code, provider=ad.provider, recorded_at=now
            )
            raise MediaDownloadUnavailableError(
                reason_code,
                "Media CDN hostname is outside the approved host allowlist for direct download or 302 redirect.",
            )

        lease = await self.ledger.acquire_slot(
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            max_concurrent_requests=actor.entitlements.max_concurrent_requests,
        )
        try:
            if selected.is_expired:
                if (
                    not grant.supports_url_refresh
                    or not actor.entitlements.can_refresh_expired_media_url
                    or not live_refresh_permitted
                    or self.refresh_callback is None
                ):
                    reason_code = "URL_EXPIRED_REFRESH_REQUIRED"
                    await self.ledger.record_pre_auth_rejection(
                        reason_code=reason_code, provider=ad.provider, recorded_at=now
                    )
                    raise MediaDownloadUnavailableError(
                        reason_code,
                        "Signed media CDN URL has expired and cannot be refreshed automatically.",
                    )
                refreshed_ad = await self.refresh_callback(ad, request)
                gateway_requests_made = 1
                if refreshed_ad is None:
                    reason_code = "REFRESH_QUOTA_OR_PROVIDER_UNAVAILABLE"
                    await self.ledger.record_pre_auth_rejection(
                        reason_code=reason_code, provider=ad.provider, recorded_at=now
                    )
                    raise MediaDownloadUnavailableError(
                        reason_code,
                        "Provider refresh returned no valid advertisement media.",
                    )
                selected = self._select_candidate(
                    refreshed_ad, request, now=self._clock().astimezone(UTC)
                )
                if (
                    selected.unsafe_reason_code is not None
                    or selected.is_expired
                    or selected.host is None
                    or selected.host not in grant.allowed_media_hosts
                ):
                    reason_code = (
                        selected.unsafe_reason_code or "URL_EXPIRED_REFRESH_REQUIRED"
                    )
                    await self.ledger.record_pre_auth_rejection(
                        reason_code=reason_code, provider=ad.provider, recorded_at=now
                    )
                    raise MediaDownloadUnavailableError(
                        reason_code,
                        "Refreshed media URL is still unavailable, expired, or unapproved.",
                    )
                used_refresh = True

            self._check_entitlement_and_size(
                selected=selected, request=request, actor=actor
            )

            request_id = uuid4()
            assert selected.host is not None
            assert selected.safe_filename is not None
            record = MediaDownloadRequestRecord(
                request_id=request_id,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                provider=ad.provider,
                library_id=ad.library_id,
                asset_kind=selected.asset_kind,
                delivery_method=request.delivery_method,
                media_host=selected.host,
                requested_at=now,
                usage_day_utc=now.date(),
                counted_against_quota=True,
            )
            quota = await self.ledger.record_authorized_request(
                record,
                daily_limit=actor.entitlements.daily_download_request_limit,
            )
        finally:
            lease.release()

        quality_label = cast(
            Literal["hd", "original", "sd", "thumbnail", "unknown"],
            selected.quality_label,
        )
        return MediaDownloadResolution(
            request_id=request_id,
            delivery_method=request.delivery_method,
            http_status=200 if request.delivery_method == "DIRECT_CDN_DOWNLOAD" else 302,
            target_url=selected.url,
            target_host=selected.host,
            safe_filename=selected.safe_filename,
            asset_kind=selected.asset_kind,
            quality_label=quality_label,
            provider=ad.provider,
            library_id=ad.library_id,
            creative_index=selected.candidate_index,
            used_refresh=used_refresh,
            gateway_requests_made=gateway_requests_made,
            quota_counted=True,
            quota_remaining=quota.remaining_requests,
        )

    def _check_source_policy_reason(
        self,
        provider: str,
        *,
        country_code: str | None,
        retention_expires_at: datetime | None,
        now: datetime,
    ) -> tuple[str, str] | None:
        policy = self.policy_registry.get(provider)
        if policy.storage_right == "denied" or not policy.allow_creative_urls:
            return (
                "SOURCE_POLICY_DENIED",
                "Source policy does not permit downloading or exposing creative media URLs.",
            )
        if (
            country_code is not None
            and country_code.strip().upper() != "ALL"
            and policy.allowed_countries is not None
            and country_code.strip().upper() not in policy.allowed_countries
        ):
            return (
                "SOURCE_COUNTRY_OUT_OF_SCOPE",
                "Source policy restricts this provider outside the requested country scope.",
            )
        if retention_expires_at is not None:
            expires_utc = (
                retention_expires_at.astimezone(UTC)
                if retention_expires_at.tzinfo is not None
                else retention_expires_at.replace(tzinfo=UTC)
            )
            if expires_utc <= now:
                return (
                    "SOURCE_RETENTION_EXPIRED",
                    "Source retention period has expired; media URL can no longer be served.",
                )
        return None

    def _evaluate_candidate_availability(
        self,
        *,
        asset: ClassifiedMediaAsset,
        policy_reason: tuple[str, str] | None,
        grant: CdnHostGrant | None,
        actor: MediaDownloadActorContext | None,
    ) -> tuple[str | None, str | None, tuple[Literal["DIRECT_CDN_DOWNLOAD", "HTTP_302_REDIRECT"], ...]]:
        if policy_reason is not None:
            return policy_reason[0], policy_reason[1], ()
        if asset.unsafe_reason_code is not None:
            return asset.unsafe_reason_code, asset.unsafe_reason, ()
        if grant is None or not grant.allows_media_download:
            return (
                "CDN_DIRECT_OR_REDIRECT_UNSUPPORTED",
                "Source provider does not have an approved CDN direct-download or redirect grant.",
                (),
            )
        if asset.host is None or not _host_matches_grant(
            asset.host, grant.allowed_media_hosts
        ):
            return (
                "CDN_HOST_NOT_ALLOWED",
                "Media CDN hostname is outside the approved host allowlist.",
                (),
            )
        if asset.is_expired:
            if (
                grant.supports_url_refresh
                and actor is not None
                and actor.entitlements.can_refresh_expired_media_url
            ):
                pass
            else:
                return (
                    "URL_EXPIRED_REFRESH_REQUIRED",
                    "Signed media CDN URL has expired.",
                    (),
                )
        if actor is not None and not self._entitlement_allows_kind(
            actor, asset.asset_kind
        ):
            return (
                "DOWNLOAD_ENTITLEMENT_REQUIRED",
                "Subscription plan does not include downloading this media type.",
                (),
            )
        methods: list[Literal["DIRECT_CDN_DOWNLOAD", "HTTP_302_REDIRECT"]] = []
        if grant.supports_direct_cdn_download:
            methods.append("DIRECT_CDN_DOWNLOAD")
        if grant.supports_http_302_redirect:
            methods.append("HTTP_302_REDIRECT")
        if not methods:
            return (
                "CDN_DIRECT_OR_REDIRECT_UNSUPPORTED",
                "CDN supports neither direct download nor HTTP 302 redirect.",
                (),
            )
        return None, None, tuple(methods)

    def _select_candidate(
        self, ad: NormalizedAd, request: MediaDownloadRequest, *, now: datetime
    ) -> ClassifiedMediaAsset:
        assets = collect_ad_media_assets(ad, now=now)
        if not assets:
            raise MediaDownloadUnavailableError(
                "NO_AUTHORIZED_MEDIA",
                "Advertisement has no creative media URLs.",
            )
        if request.creative_index is not None:
            for item in assets:
                if item.candidate_index == request.creative_index:
                    if (
                        request.asset_kind != "best"
                        and item.asset_kind != request.asset_kind
                    ):
                        raise MediaDownloadUnavailableError(
                            "NO_AUTHORIZED_MEDIA",
                            "Selected creative does not match the requested media type.",
                        )
                    return item
            raise MediaDownloadUnavailableError(
                "NO_AUTHORIZED_MEDIA",
                "Requested creative index does not exist on this advertisement.",
            )

        if request.asset_kind != "best":
            matching = [a for a in assets if a.asset_kind == request.asset_kind]
            if not matching and request.include_thumbnail_fallback and request.asset_kind == "video":
                matching = [a for a in assets if a.asset_kind == "thumbnail"]
            if not matching:
                raise MediaDownloadUnavailableError(
                    "NO_AUTHORIZED_MEDIA",
                    f"Advertisement has no {request.asset_kind} media available.",
                )
            matching.sort(key=lambda item: (item.unsafe_reason_code is not None, item.quality_rank, item.candidate_index))
            return matching[0]

        candidates = list(assets)
        if not request.include_thumbnail_fallback:
            non_thumb = [a for a in candidates if a.asset_kind != "thumbnail"]
            if non_thumb:
                candidates = non_thumb
        candidates.sort(
            key=lambda item: (
                item.unsafe_reason_code is not None,
                0 if item.asset_kind == "video" else (1 if item.asset_kind == "image" else 2),
                item.quality_rank,
                item.candidate_index,
            )
        )
        return candidates[0]

    @staticmethod
    def _entitlement_allows_kind(
        actor: MediaDownloadActorContext, kind: MediaDownloadAssetKind
    ) -> bool:
        ent = actor.entitlements
        return {
            "video": ent.can_download_video,
            "image": ent.can_download_image,
            "thumbnail": ent.can_download_thumbnail,
        }[kind]

    def _check_entitlement_and_size(
        self,
        *,
        selected: ClassifiedMediaAsset,
        request: MediaDownloadRequest,
        actor: MediaDownloadActorContext,
    ) -> None:
        if not self._entitlement_allows_kind(actor, selected.asset_kind):
            raise MediaDownloadEntitlementError()

        runtime_max = (
            self.settings.video_max_bytes
            if selected.asset_kind == "video"
            else self.settings.max_image_size_mb * 1024 * 1024
        )
        entitlement_max = actor.entitlements.max_declared_bytes
        effective_max = (
            min(entitlement_max, runtime_max)
            if entitlement_max is not None
            else runtime_max
        )
        if (
            request.declared_size_bytes is not None
            and request.declared_size_bytes > effective_max
        ):
            raise MediaDownloadSizeLimitError()
