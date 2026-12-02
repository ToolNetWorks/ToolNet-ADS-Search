import asyncio
import time

from backend.app.core.config import Settings, get_settings
from backend.app.providers.gateway.schemas import GatewayRequest
from backend.app.schemas.ads import AdMedia
from backend.app.services.media.recognition import VideoProductRecognitionService
from backend.app.services.media.sources.downloader import VideoDownloadService
from backend.app.services.media.sources.exceptions import (
    VideoDownloadTimeoutError,
    VideoURLDisabledError,
    VideoURLValidationError,
)
from backend.app.services.media.sources.registry import VideoSourceRegistry
from backend.app.services.media.sources.resolver import VideoURLResolver
from backend.app.services.media.sources.schemas import VideoURLRecognitionResult


class VideoURLRecognitionService:
    def __init__(
        self,
        *,
        settings: Settings | None = None,
        registry: VideoSourceRegistry | None = None,
        downloader: VideoDownloadService | None = None,
        recognizer: VideoProductRecognitionService | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.registry = registry or VideoSourceRegistry(self.settings)
        self.resolver = VideoURLResolver(direct_hosts=self.registry.direct_hosts)
        self.downloader = downloader or VideoDownloadService(self.settings)
        self.recognizer = recognizer or VideoProductRecognitionService(
            settings=self.settings
        )

    async def recognize(
        self, url: str, *, country: str | None = None
    ) -> VideoURLRecognitionResult:
        return await self._recognize(url, country=country, ads_media=False)

    async def recognize_ad_media(
        self, media: AdMedia, *, country: str | None = None
    ) -> VideoURLRecognitionResult:
        """Consume an already obtained ADS API media record, without calling ADS API."""
        if media.type != "video":
            raise VideoURLValidationError()
        return await self._recognize(media.url, country=country, ads_media=True)

    def preflight(
        self, url: str, *, country: str | None = None, ads_media: bool = False
    ) -> None:
        """Validate feature flags, country, URL safety, and Vision readiness offline."""
        if not self.settings.video_url_enabled:
            raise VideoURLDisabledError()
        context = GatewayRequest(
            country=self.settings.default_country if country is None else country
        )
        source = self.resolver.resolve(url, ads_media=ads_media)
        self.registry.get(source.source_platform)
        self.recognizer.preflight(country=context.country)

    async def _recognize(
        self, url: str, *, country: str | None, ads_media: bool
    ) -> VideoURLRecognitionResult:
        if not self.settings.video_url_enabled:
            raise VideoURLDisabledError()
        context = GatewayRequest(
            country=self.settings.default_country if country is None else country
        )
        started = time.monotonic()
        source = self.resolver.resolve(url, ads_media=ads_media)
        adapter = self.registry.get(source.source_platform)
        try:
            async with asyncio.timeout(self.settings.video_download_timeout):
                media = await adapter.resolve(source)
        except TimeoutError:
            raise VideoDownloadTimeoutError() from None
        async with self.downloader.download(media) as path:
            result = await self.recognizer.recognize(path, country=context.country)
        return VideoURLRecognitionResult(
            source_platform=source.source_platform,
            source_video_id=source.source_video_id,
            normalized_source_url=source.normalized_source_url,
            video_sha256=result.video_sha256,
            duration_seconds=result.duration_seconds,
            recognition=result.recognition,
            keywords=result.keywords,
            search_queries=result.search_queries,
            processing_time_ms=(time.monotonic() - started) * 1000,
        )
