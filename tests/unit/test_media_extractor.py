import pytest

from backend.app.core.config import Settings
from backend.app.services.media import extractor
from backend.app.services.media.exceptions import (
    VideoInvalidStreamError,
    VideoOutputLimitError,
)
from backend.app.services.media.schemas import VideoMetadata


@pytest.mark.asyncio
@pytest.mark.parametrize("output_kind", ["missing", "empty", "oversize"])
async def test_bad_extractor_output_is_bounded_and_removed(
    tmp_path, monkeypatch, output_kind
):
    output = tmp_path / "frame.jpg"

    async def bad_ffmpeg(*arguments, **kwargs):
        if output_kind == "missing":
            return b""
        output.write_bytes(b"x" * (101 if output_kind == "oversize" else 0))
        return b""

    monkeypatch.setattr(extractor, "run_process", bad_ffmpeg)
    metadata = VideoMetadata(
        duration_seconds=1,
        width=320,
        height=180,
        fps=30,
        codec="h264",
        stream_index=0,
        container="mov",
        orientation="landscape",
    )
    error = (
        VideoOutputLimitError if output_kind == "oversize" else VideoInvalidStreamError
    )
    with pytest.raises(error):
        await extractor.extract_frame(
            tmp_path / "source.mp4",
            output,
            0,
            metadata,
            Settings(_env_file=None, vision_max_image_bytes=100),
        )
    assert not output.exists()
