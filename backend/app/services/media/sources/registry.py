from collections.abc import Sequence

from backend.app.core.config import Settings
from backend.app.services.media.sources.adapters.direct import DirectVideoAdapter
from backend.app.services.media.sources.adapters.facebook import FacebookVideoAdapter
from backend.app.services.media.sources.adapters.instagram import InstagramVideoAdapter
from backend.app.services.media.sources.adapters.tiktok import TikTokVideoAdapter
from backend.app.services.media.sources.base import VideoSourceAdapter
from backend.app.services.media.sources.exceptions import (
    VideoSourceContractError,
    VideoURLDisabledError,
)
from backend.app.services.media.sources.schemas import SourceContract, SourcePlatform


def source_enabled(settings: Settings, platform: SourcePlatform) -> bool:
    return (
        settings.video_url_enabled
        and {
            "facebook": settings.video_source_facebook_enabled,
            "instagram": settings.video_source_instagram_enabled,
            "tiktok": settings.video_source_tiktok_enabled,
            "direct": settings.video_source_direct_enabled,
            "ads_api": settings.video_source_direct_enabled,
        }[platform]
    )


class VideoSourceRegistry:
    def __init__(
        self,
        settings: Settings,
        *,
        contracts: Sequence[SourceContract] = (),
        facebook_adapter: FacebookVideoAdapter | None = None,
        instagram_adapter: InstagramVideoAdapter | None = None,
    ) -> None:
        self.settings = settings
        # Bare SourceContract objects never enable social adapters on their own; social
        # sources require a verified backend adapter/contract binding.
        if any(
            contract.source_platform not in {"direct", "ads_api"}
            for contract in contracts
        ):
            raise VideoSourceContractError()
        if len({contract.source_platform for contract in contracts}) != len(contracts):
            raise VideoSourceContractError()
        by_platform = {contract.source_platform: contract for contract in contracts}
        self._adapters: dict[SourcePlatform, VideoSourceAdapter] = {
            "facebook": facebook_adapter or FacebookVideoAdapter(),
            "instagram": instagram_adapter or InstagramVideoAdapter(),
            "tiktok": TikTokVideoAdapter(),
            "direct": DirectVideoAdapter(by_platform.get("direct")),
            "ads_api": DirectVideoAdapter(by_platform.get("ads_api"), ads_media=True),
        }

    def get(self, platform: SourcePlatform) -> VideoSourceAdapter:
        if not source_enabled(self.settings, platform):
            raise VideoURLDisabledError()
        adapter = self._adapters[platform]
        if adapter.contract is None:
            raise VideoSourceContractError()
        return adapter

    @property
    def direct_hosts(self) -> frozenset[str]:
        contract = self._adapters["direct"].contract
        return contract.allowed_media_hosts if contract else frozenset()
