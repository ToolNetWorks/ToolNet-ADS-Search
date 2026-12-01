from typing import Literal

from backend.app.services.media.sources.base import VideoSourceAdapter


class InstagramVideoAdapter(VideoSourceAdapter):
    """No endpoint, credential, scraping or implicit downloader is invented."""

    source_platform: Literal["instagram"] = "instagram"
