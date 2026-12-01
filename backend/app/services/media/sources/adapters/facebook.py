from typing import Literal

from backend.app.services.media.sources.base import VideoSourceAdapter


class FacebookVideoAdapter(VideoSourceAdapter):
    """URL classification exists; no authorized ToolNet video API contract found."""

    source_platform: Literal["facebook"] = "facebook"
