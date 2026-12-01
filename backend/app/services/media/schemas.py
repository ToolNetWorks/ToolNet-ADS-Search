from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from backend.app.services.vision.schemas import PreparedImage

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
PositiveFloat = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class MediaSchema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class VideoMetadata(MediaSchema):
    duration_seconds: PositiveFloat
    width: int = Field(ge=1, le=16384)
    height: int = Field(ge=1, le=16384)
    fps: float = Field(gt=0, le=240)
    codec: str = Field(min_length=1, max_length=64)
    rotation_degrees: Literal[0, 90, 180, 270] = 0
    orientation: Literal["landscape", "portrait", "square"]
    stream_index: int = Field(ge=0)
    container: Literal["mov", "webm"]


class FrameQuality(MediaSchema):
    brightness: float = Field(ge=0, le=1)
    dark_fraction: float = Field(ge=0, le=1)
    clipped_fraction: float = Field(ge=0, le=1)
    sharpness: float = Field(ge=0)
    detail_coverage: float = Field(ge=0, le=1)
    score: float = Field(ge=0, le=1)


class VideoFrame(MediaSchema):
    timestamp_seconds: float = Field(ge=0)
    width: int = Field(ge=1, le=1280)
    height: int = Field(ge=1, le=1280)
    sha256: Sha256
    perceptual_hash: str = Field(pattern=r"^[0-9a-f]{16}$")
    quality: FrameQuality
    # Reuse Vision's payload contract; bytes never enter repr/JSON/model_dump.
    image: PreparedImage = Field(repr=False, exclude=True)


class VideoProcessingResult(MediaSchema):
    video_sha256: Sha256
    duration_seconds: PositiveFloat
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    fps: PositiveFloat
    codec: str
    orientation: Literal["landscape", "portrait", "square"]
    rotation_degrees: Literal[0, 90, 180, 270]
    candidate_frame_count: int = Field(ge=0, le=12)
    processing_time_ms: float = Field(ge=0)
    selected_frames: tuple[VideoFrame, ...] = Field(max_length=4)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def selected_frame_count(self) -> int:
        return len(self.selected_frames)
