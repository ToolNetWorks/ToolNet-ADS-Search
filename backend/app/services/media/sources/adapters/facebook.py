"""Facebook Video/Reels adapter integrated with FacebookMediaProvider capability checks."""

from __future__ import annotations

from typing import ClassVar, Literal

from backend.app.providers.media.facebook import FacebookMediaProvider
from backend.app.services.media.sources.base import VideoSourceAdapter
from backend.app.services.media.sources.exceptions import VideoSourceContractError
from backend.app.services.media.sources.schemas import (
    AuthorizedMedia,
    ResolvedVideoURL,
    SourceContract,
)


class FacebookVideoAdapter(VideoSourceAdapter):
    """Fail-closed until Facebook Data API exposes a single-video media URL endpoint."""

    source_platform: Literal["facebook"] = "facebook"
    missing_capabilities: ClassVar[tuple[str, ...]] = (
        FacebookMediaProvider.MISSING_CAPABILITIES
    )

    def __init__(
        self,
        *,
        contract: SourceContract | None = None,
        provider: FacebookMediaProvider | None = None,
    ) -> None:
        self.provider = provider
        # Facebook Data API v4.0.0 OpenAPI has no single-video/reel MP4 download URL
        # resolution endpoint (only page UID/details/reels list). Never guess an endpoint.
        self.contract: SourceContract | None = None
        if contract is not None or (
            provider is not None and provider.SUPPORTS_SINGLE_VIDEO_DOWNLOAD
        ):
            self.contract = None

    async def resolve(self, source: ResolvedVideoURL) -> AuthorizedMedia:
        raise VideoSourceContractError()
