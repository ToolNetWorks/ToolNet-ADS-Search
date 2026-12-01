"""Synthetic prepared frames and a mocked Vision provider, with no real credentials."""

from hashlib import sha256

from backend.app.core.config import Settings
from backend.app.services.media.schemas import VideoProcessingResult
from backend.app.services.media.selector import assess_frame
from backend.app.services.vision.preprocessor import ImagePreprocessor
from backend.app.services.vision.schemas import PreparedVideoFrame
from tests.fixtures.vision import make_image


def video_vision_settings(**overrides):
    values = {
        "_env_file": None,
        "vision_api_base_url": "https://vision.test/v1",
        "vision_api_key": "offline-video-test-key",
        "vision_model": "offline-video-model",
        "vision_live_requests_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def prepared_video_frames(count=4, *, image_format="JPEG"):
    preprocessor = ImagePreprocessor(video_vision_settings())
    return tuple(
        PreparedVideoFrame(
            timestamp_seconds=0.125 + index * 0.4,
            image=preprocessor.prepare(
                make_image(image_format, size=(96 + index * 8, 64))
            ),
        )
        for index in range(count)
    )


def processed_video(count=4):
    return VideoProcessingResult(
        video_sha256=sha256(b"synthetic-local-video").hexdigest(),
        duration_seconds=2,
        width=320,
        height=180,
        fps=8,
        codec="h264",
        orientation="landscape",
        rotation_degrees=0,
        candidate_frame_count=12,
        selected_frames=tuple(
            assess_frame(frame.image, frame.timestamp_seconds)
            for frame in prepared_video_frames(count)
        ),
        processing_time_ms=5,
    )
