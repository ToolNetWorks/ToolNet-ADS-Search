import random
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter

from backend.app.core.config import Settings
from backend.app.services.media.fingerprint import (
    hamming_distance,
    is_similar,
    perceptual_hash,
)
from backend.app.services.media.selector import assess_frame, select_frames
from backend.app.services.vision.preprocessor import ImagePreprocessor


def prepared(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return ImagePreprocessor(Settings(_env_file=None)).prepare(buffer.getvalue())


def detailed_image(seed=1):
    randomizer = random.Random(seed)
    image = Image.new("RGB", (256, 192))
    image.putdata(
        [
            tuple(randomizer.randrange(30, 230) for _ in range(3))
            for _ in range(image.width * image.height)
        ]
    )
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 20, 90, 100), fill=(240, 240, 240))
    return image


def test_perceptual_hash_ignores_encoding_and_small_brightness_changes():
    with detailed_image() as source:
        original = perceptual_hash(source)
        with source.point(lambda pixel: min(255, pixel + 8)) as brightened:
            assert is_similar(original, perceptual_hash(brightened))
    assert len(original) == 16
    assert hamming_distance(original, original) == 0
    assert hamming_distance("0" * 16, "f" * 16) == 64
    assert not is_similar("0" * 16, "f" * 16)


def test_black_white_and_heavily_blurred_frames_are_rejected():
    with (
        Image.new("RGB", (256, 192), "black") as black,
        Image.new("RGB", (256, 192), "white") as white,
        detailed_image() as source,
        source.filter(ImageFilter.GaussianBlur(14)) as blurred,
    ):
        frames = [
            assess_frame(prepared(image), index)
            for index, image in enumerate((black, white, blurred))
        ]
    assert frames[0].quality.dark_fraction == 1
    assert frames[2].quality.sharpness < 12
    assert select_frames(frames, 4) == ()


def test_selection_keeps_best_duplicate_and_orders_by_timestamp():
    with detailed_image() as source:
        good = assess_frame(prepared(source), 2)
        duplicate = good.model_copy(update={"timestamp_seconds": 1.0})
        worse = good.model_copy(
            update={
                "timestamp_seconds": 0.0,
                "quality": good.quality.model_copy(update={"score": 0.01}),
            }
        )
        different = good.model_copy(
            update={
                "timestamp_seconds": 3.0,
                "perceptual_hash": f"{int(good.perceptual_hash, 16) ^ (2**64 - 1):016x}",
            }
        )
    selected = select_frames([good, worse, duplicate, different], 4)
    assert [frame.timestamp_seconds for frame in selected] == [1, 3]
    assert select_frames([good, different], 1) == (good,)


def test_quality_metrics_are_finite_and_payload_is_private():
    with detailed_image() as source:
        frame = assess_frame(prepared(source), 0.5)
    assert 0 <= frame.quality.score <= 1
    assert frame.quality.sharpness > 12
    assert frame.quality.detail_coverage >= 0.75
    assert "image" not in frame.model_dump()
    assert "data" not in frame.model_dump_json()
    assert repr(frame.image.data) not in repr(frame)


def test_selection_has_a_hard_limit_with_distinct_frames():
    with detailed_image() as source:
        frame = assess_frame(prepared(source), 0)
    candidates = [
        frame.model_copy(
            update={
                "timestamp_seconds": float(index),
                "perceptual_hash": f"{(0xFF << (index * 8)):016x}",
            }
        )
        for index in range(8)
    ]
    assert len(select_frames(candidates, 4)) == 4
    assert len(select_frames(candidates, 100)) == 4
    assert select_frames(candidates, 0) == ()


def test_tiny_frames_do_not_break_quality_analysis():
    with Image.new("RGB", (2, 2), "gray") as source:
        frame = assess_frame(prepared(source), 0)
    assert frame.quality.sharpness == 0
    assert select_frames([frame], 4) == ()
