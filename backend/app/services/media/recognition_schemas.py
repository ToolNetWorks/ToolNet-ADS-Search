from pydantic import Field, computed_field

from backend.app.services.media.schemas import (
    FrameQuality,
    MediaSchema,
    PositiveFloat,
    Sha256,
)
from backend.app.services.search.schemas import SearchQuery
from backend.app.services.vision.schemas import KeywordSuggestions, ProductRecognition


class AnalyzedVideoFrame(MediaSchema):
    """Traceable selected-frame metadata, without image bytes or source paths."""

    timestamp_seconds: float = Field(ge=0)
    sha256: Sha256
    width: int = Field(ge=1, le=1280)
    height: int = Field(ge=1, le=1280)
    quality: FrameQuality


class VideoProductRecognitionResult(MediaSchema):
    video_sha256: Sha256
    duration_seconds: PositiveFloat
    analyzed_frames: tuple[AnalyzedVideoFrame, ...] = Field(min_length=1, max_length=4)
    recognition: ProductRecognition
    keywords: KeywordSuggestions
    search_queries: list[SearchQuery] = Field(max_length=11)
    elapsed_ms: float = Field(ge=0)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def analyzed_frame_count(self) -> int:
        return len(self.analyzed_frames)
