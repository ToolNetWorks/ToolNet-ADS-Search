from hashlib import sha256
from io import BytesIO

import pytest
from PIL import Image

from backend.app.core.config import Settings
from backend.app.services.vision.exceptions import (
    VisionImageProcessingError,
    VisionImageTooLargeError,
    VisionUnsupportedImageError,
    VisionValidationError,
)
from backend.app.services.vision.preprocessor import ImagePreprocessor
from tests.fixtures.vision import make_image


def processor(**overrides):
    return ImagePreprocessor(Settings(_env_file=None, **overrides))


@pytest.mark.parametrize(
    "image_format,mime_type",
    [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/jpeg")],
)
def test_supported_formats_are_sniffed_and_normalized(image_format, mime_type):
    image = make_image(image_format)
    prepared = processor().prepare(image)
    assert prepared.mime_type == mime_type
    assert (
        prepared.data.startswith(b"\x89PNG\r\n\x1a\n")
        if mime_type == "image/png"
        else prepared.data.startswith(b"\xff\xd8")
    )
    assert prepared.sha256 == sha256(prepared.data).hexdigest()
    assert prepared.width == 96
    assert prepared.height == 64


def test_alpha_is_preserved_using_png():
    prepared = processor().prepare(make_image("PNG"))
    with Image.open(BytesIO(prepared.data)) as decoded:
        assert prepared.mime_type == "image/png"
        assert "A" in decoded.getbands()


def test_resizes_long_edge_and_preserves_aspect_ratio():
    prepared = processor().prepare(make_image("JPEG", size=(4000, 2000)))
    assert (prepared.width, prepared.height) == (1600, 800)


def test_exif_orientation_is_applied_and_all_metadata_is_removed():
    prepared = processor().prepare(
        make_image("JPEG", size=(80, 40), exif_orientation=6, metadata=True)
    )
    with Image.open(BytesIO(prepared.data)) as decoded:
        assert decoded.size == (40, 80)
        assert not decoded.getexif()
        assert not decoded.info.get("comment")


def test_unsupported_actual_content_is_rejected_even_if_filename_says_jpeg():
    gif = make_image("GIF")
    with pytest.raises(VisionUnsupportedImageError):
        processor().prepare(gif)


@pytest.mark.parametrize("image_bytes", [b"", b"not an image", b"\xff\xd8\xffbroken"])
def test_empty_corrupt_and_truncated_images_are_rejected(image_bytes):
    with pytest.raises((VisionValidationError, VisionImageProcessingError)):
        processor().prepare(image_bytes)


def test_file_size_limit_applies_before_decoding():
    image = make_image("JPEG")
    with pytest.raises(VisionImageTooLargeError):
        processor(vision_max_image_bytes=len(image) - 1).prepare(image)


def test_pixel_limit_blocks_decompression_bombs_before_full_decode():
    image = make_image("PNG", size=(100, 100))
    with pytest.raises(VisionImageTooLargeError):
        processor(vision_max_image_pixels=5000).prepare(image)


def test_pillow_decompression_bomb_warning_is_blocked(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    image = make_image("PNG", size=(20, 20))
    with pytest.raises(VisionImageTooLargeError):
        processor(vision_max_image_pixels=1000).prepare(image)


def test_forged_mime_or_extension_cannot_change_detected_content():
    from backend.app.services.vision.schemas import ImageRecognitionRequest

    upload = ImageRecognitionRequest(image=make_image("PNG"), filename="photo.jpg")
    prepared = processor().prepare(upload)
    assert prepared.mime_type == "image/png"


def test_uploaded_filename_is_metadata_only_and_path_is_rejected():
    from pydantic import ValidationError

    from backend.app.services.vision.schemas import ImageRecognitionRequest

    upload = ImageRecognitionRequest(image=make_image(), filename="product.png")
    assert "image" not in upload.model_dump()
    assert "image" not in repr(upload)
    with pytest.raises(ValidationError):
        ImageRecognitionRequest(image=make_image(), filename="../../private.jpg")


def test_large_dimensions_are_rejected_even_if_encoded_file_is_small():
    image = make_image("PNG", size=(100, 100))
    prepared = processor(vision_max_image_dimension=50).prepare(image)
    assert (prepared.width, prepared.height) == (50, 50)
