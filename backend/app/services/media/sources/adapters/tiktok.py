from typing import Literal

from backend.app.services.media.sources.base import VideoSourceAdapter


class TikTokVideoAdapter(VideoSourceAdapter):
    """Requires a verified and authorized ToolNet backend before implementation."""

    source_platform: Literal["tiktok"] = "tiktok"
