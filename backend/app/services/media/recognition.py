import time
from pathlib import Path

from backend.app.core.config import Settings, get_settings
from backend.app.providers.gateway.schemas import GatewayRequest
from backend.app.services.media.exceptions import VideoNoUsableFramesError
from backend.app.services.media.recognition_schemas import (
    AnalyzedVideoFrame,
    VideoProductRecognitionResult,
)
from backend.app.services.media.video import VideoProcessingService
from backend.app.services.vision.client import OpenAICompatibleVisionClient
from backend.app.services.vision.keywords import KeywordGenerator
from backend.app.services.vision.schemas import KeywordSuggestions, PreparedVideoFrame


class VideoProductRecognitionService:
    """Local video → selected frames → one joint recognition → prepared queries.

    Reuses Video Processing and Vision; never downloads media or executes searches.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        processor: VideoProcessingService | None = None,
        client: OpenAICompatibleVisionClient | None = None,
        keyword_generator: KeywordGenerator | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.processor = processor or VideoProcessingService(self.settings)
        self.client = client or OpenAICompatibleVisionClient(self.settings)
        self.keyword_generator = keyword_generator or KeywordGenerator()

    def preflight(self, *, country: str | None = None) -> str:
        """Validate country and Vision availability before processing or charging quota."""
        context = GatewayRequest(
            country=self.settings.default_country if country is None else country
        )
        if isinstance(self.client, OpenAICompatibleVisionClient):
            self.client.ensure_available()
        return context.country

    async def recognize(
        self, source: Path | str, *, country: str | None = None
    ) -> VideoProductRecognitionResult:
        # Reuse the engine's country contract before spending work or an AI request.
        resolved_country = self.preflight(country=country)
        started = time.monotonic()
        video = await self.processor.process(source)
        if not video.selected_frames:
            raise VideoNoUsableFramesError()
        frames = tuple(
            PreparedVideoFrame(
                timestamp_seconds=frame.timestamp_seconds, image=frame.image
            )
            for frame in video.selected_frames
        )
        recognition = await self.client.analyze_frames(frames)
        # Ambiguous/no primary product must not start searches for overlay text.
        keywords = (
            self.keyword_generator.generate(recognition)
            if recognition.product_name is not None
            else KeywordSuggestions(
                primary_keyword=None,
                alternative_keywords_vi=[],
                alternative_keywords_en=[],
            )
        )
        queries = self.keyword_generator.to_search_queries(
            keywords, country=resolved_country
        )
        return VideoProductRecognitionResult(
            video_sha256=video.video_sha256,
            duration_seconds=video.duration_seconds,
            analyzed_frames=tuple(
                AnalyzedVideoFrame(
                    timestamp_seconds=frame.timestamp_seconds,
                    sha256=frame.sha256,
                    width=frame.width,
                    height=frame.height,
                    quality=frame.quality,
                )
                for frame in video.selected_frames
            ),
            recognition=recognition,
            keywords=keywords,
            search_queries=queries,
            elapsed_ms=(time.monotonic() - started) * 1000,
        )
