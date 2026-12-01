import json

import pytest

from backend.app.core.config import Settings
from backend.app.services.media.exceptions import (
    VideoInvalidStreamError,
    VideoTooLongError,
    VideoUnsupportedFormatError,
)
from backend.app.services.media.extractor import candidate_timestamps
from backend.app.services.media.probe import parse_metadata, sniff_container


def probe_document():
    return {
        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "2.0"},
        "streams": [
            {
                "index": 0,
                "codec_type": "video",
                "codec_name": "h264",
                "width": 320,
                "height": 180,
                "avg_frame_rate": "30000/1001",
                "duration": "2.0",
                "sample_aspect_ratio": "1:1",
            }
        ],
    }


def parse(document):
    return parse_metadata(
        json.dumps(document).encode(), "mov", Settings(_env_file=None)
    )


def test_metadata_rotation_and_fractional_fps():
    document = probe_document()
    document["streams"][0]["side_data_list"] = [{"rotation": -90}]
    result = parse(document)
    assert (result.width, result.height) == (180, 320)
    assert result.orientation == "portrait"
    assert result.rotation_degrees == 270
    assert result.fps == pytest.approx(29.97, abs=0.01)


@pytest.mark.parametrize(
    "name,value",
    [
        ("width", 0),
        ("height", -1),
        ("width", 100000),
        ("avg_frame_rate", "0/0"),
        ("avg_frame_rate", "nan"),
        ("avg_frame_rate", "1000/1"),
        ("codec_name", ""),
        ("duration", "inf"),
        ("sample_aspect_ratio", "2:1"),
        ("tags", {"rotate": 45}),
    ],
)
def test_bad_stream_metadata_is_rejected(name, value):
    document = probe_document()
    document["streams"][0][name] = value
    with pytest.raises(VideoInvalidStreamError):
        parse(document)


@pytest.mark.parametrize(
    "document",
    [
        None,
        [],
        {},
        {"format": []},
        {"format": {"format_name": "mov"}, "streams": [None]},
    ],
)
def test_malformed_probe_documents_are_sanitized(document):
    with pytest.raises(VideoInvalidStreamError):
        parse(document)


def test_missing_video_and_overlong_container_are_rejected():
    document = probe_document()
    document["streams"] = []
    with pytest.raises(VideoInvalidStreamError):
        parse(document)
    document = probe_document()
    document["format"]["duration"] = "181"
    with pytest.raises(VideoTooLongError):
        parse(document)


@pytest.mark.parametrize(
    "header",
    [
        b"",
        b"bad video",
        b"#EXTM3U\nhttps://example.invalid",
        b"\x1a\x45\xdf\xa3\x42\x82\x88matroska",
        b"\x00\x00\x00\x18ftypavif00000000",
    ],
)
def test_non_video_containers_and_playlists_are_rejected(header):
    with pytest.raises(VideoUnsupportedFormatError):
        sniff_container(header)


def test_sniff_container_checks_content():
    assert sniff_container(b"\x00\x00\x00\x18ftypisom00000000") == "mov"
    assert sniff_container(b"\x1a\x45\xdf\xa3\x87\x42\x82\x84webm") == "webm"


def test_timestamps_cover_duration_with_a_strict_cap():
    timestamps = candidate_timestamps(180, 12, 30)
    assert len(timestamps) == 12
    assert timestamps[0] == 0
    assert timestamps[-1] == pytest.approx(180 - 1 / 30)
    assert len(candidate_timestamps(0.01, 12, 30)) == 1
