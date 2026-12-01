import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings


def test_video_settings_defaults():
    settings = Settings(_env_file=None)
    assert settings.video_max_bytes == 104857600
    assert settings.video_max_duration == 180
    assert settings.video_candidate_frames == 12
    assert settings.video_selected_frames == 4
    assert settings.video_frame_max_dimension == 1280
    assert settings.video_process_timeout == 60
    assert settings.video_max_concurrent_jobs == 1
    assert settings.video_ffmpeg_threads == 2
    assert settings.ffmpeg_path == "ffmpeg"
    assert settings.ffprobe_path == "ffprobe"


@pytest.mark.parametrize(
    "name,value",
    [
        ("video_max_bytes", 0),
        ("video_max_bytes", 104857601),
        ("video_max_duration", 0),
        ("video_max_duration", 181),
        ("video_max_duration", float("nan")),
        ("video_max_duration", float("inf")),
        ("video_candidate_frames", 0),
        ("video_candidate_frames", 13),
        ("video_selected_frames", 0),
        ("video_selected_frames", 5),
        ("video_frame_max_dimension", 0),
        ("video_frame_max_dimension", 1281),
        ("video_process_timeout", 0),
        ("video_process_timeout", 301),
        ("video_process_timeout", float("nan")),
        ("video_process_timeout", float("inf")),
        ("video_max_concurrent_jobs", 0),
        ("video_max_concurrent_jobs", 5),
        ("video_ffmpeg_threads", 0),
        ("video_ffmpeg_threads", 9),
        ("ffmpeg_path", ""),
        ("ffmpeg_path", " \t"),
        ("ffmpeg_path", "ffmpeg\x00"),
        ("ffprobe_path", ""),
        ("ffprobe_path", "ffprobe\n"),
    ],
)
def test_invalid_video_configuration_is_rejected(name, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{name: value})


def test_selected_count_cannot_exceed_candidate_count():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, video_candidate_frames=2, video_selected_frames=3)


def test_video_environment_values_are_loaded(monkeypatch):
    monkeypatch.setenv("VIDEO_MAX_DURATION", "42")
    monkeypatch.setenv("VIDEO_CANDIDATE_FRAMES", "6")
    monkeypatch.setenv("FFMPEG_PATH", "/usr/bin/ffmpeg")
    settings = Settings(_env_file=None)
    assert settings.video_max_duration == 42
    assert settings.video_candidate_frames == 6
    assert settings.ffmpeg_path == "/usr/bin/ffmpeg"
