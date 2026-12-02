"""Instagram Reels adapter integrated with InstagramMediaProvider (/reel/details)."""

from __future__ import annotations

from typing import ClassVar, Literal

from backend.app.core.exceptions import LiveRequestsDisabledError
from backend.app.providers.media.exceptions import (
    MediaProviderConfigurationError,
    MediaProviderError,
)
from backend.app.providers.media.instagram import InstagramMediaProvider
from backend.app.providers.media.schemas import InstagramProviderMode
from backend.app.services.media.sources.adapters._social import (
    extract_media_url_from_path,
    map_media_provider_error,
)
from backend.app.services.media.sources.base import VideoSourceAdapter
from backend.app.services.media.sources.exceptions import (
    VideoSourceContractError,
    VideoURLValidationError,
)
from backend.app.services.media.sources.schemas import (
    AuthorizedMedia,
    ResolvedVideoURL,
    SourceContract,
)
from backend.app.services.media.sources.security import validate_contract, validate_url


class InstagramVideoAdapter(VideoSourceAdapter):
    """Resolve an allowed Instagram Reel URL through InstagramMediaProvider.

    Because `/openapi.json` v2.1.0 leaves the 200 schema of `/reel/details` as `{}`
    and declares no CDN `allowed_media_hosts`, this adapter remains fail-closed
    unless given BOTH a reviewed `SourceContract`, an `InstagramMediaProvider`, and
    an explicitly verified `media_url_path`.
    """

    source_platform: Literal["instagram"] = "instagram"
    missing_capabilities: ClassVar[tuple[str, ...]] = (
        InstagramMediaProvider.MISSING_CAPABILITIES
    )

    def __init__(
        self,
        *,
        contract: SourceContract | None = None,
        provider: InstagramMediaProvider | None = None,
        media_url_path: tuple[str, ...] | None = None,
        preferred_provider: InstagramProviderMode | None = None,
    ) -> None:
        self.provider = provider
        self.media_url_path = media_url_path
        self.preferred_provider = preferred_provider
        self.contract: SourceContract | None = None

        if contract is None or provider is None or not media_url_path:
            return
        if any(not isinstance(part, str) or not part.strip() for part in media_url_path):
            raise VideoSourceContractError()
        validate_contract(contract)
        if contract.source_platform != "instagram":
            raise VideoSourceContractError()
        self.contract = contract

    async def resolve(self, source: ResolvedVideoURL) -> AuthorizedMedia:
        if (
            self.contract is None
            or self.provider is None
            or not self.media_url_path
        ):
            raise VideoSourceContractError()
        if source.source_platform != "instagram" or not source.normalized_source_url:
            raise VideoURLValidationError()
        try:
            payload = await self.provider.get_reel_details(
                url=source.normalized_source_url,
                provider=self.preferred_provider,
            )
        except (
            LiveRequestsDisabledError,
            MediaProviderConfigurationError,
            MediaProviderError,
        ) as exc:
            raise map_media_provider_error(exc) from None
        raw_media_url = extract_media_url_from_path(payload, self.media_url_path)
        validated_url, _ = validate_url(raw_media_url, self.contract.allowed_media_hosts)
        return AuthorizedMedia(
            source=source, contract=self.contract, url=validated_url
        )
