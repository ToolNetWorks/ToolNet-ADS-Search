"""Synthetic product evidence; no downloaded media or source credentials."""

from hashlib import sha256

from backend.app.services.matching import (
    MatchCandidate,
    ProductProfile,
    VisualFingerprint,
)
from backend.app.services.media.recognition_schemas import (
    AnalyzedVideoFrame,
    VideoProductRecognitionResult,
)
from backend.app.services.media.schemas import FrameQuality
from backend.app.services.vision.keywords import KeywordGenerator
from backend.app.services.vision.schemas import (
    ProductRecognition,
    ProductRecognitionResult,
)
from tests.fixtures.vision import recognition_payload

IMAGE_SHA = sha256(b"prepared-image-fixture").hexdigest()
OTHER_SHA = sha256(b"different-prepared-image-fixture").hexdigest()
DHASH = "1234567890abcdef"


def product(**changes) -> ProductProfile:
    values: dict[str, object] = {
        "name": "Bình giữ nhiệt Atlas T-500", "brand": "Atlas", "model": "T-500",
        "category": "Bình giữ nhiệt", "colors": ("xanh navy",),
        "materials": ("thép không gỉ",), "features": ("nắp vặn", "dung tích 500 ml"),
        "visuals": (VisualFingerprint(sha256=IMAGE_SHA, perceptual_hash=DHASH),),
        "evidence_reference": "synthetic product record",
    }
    values.update(changes)
    return ProductProfile.model_validate(values)


def candidate(library_id="1", *, provider="fixture", profile=None, **changes):
    return MatchCandidate(
        provider=provider, library_id=library_id,
        profile=product(**changes) if profile is None else profile,
    )


def recognition(**changes) -> ProductRecognition:
    payload = recognition_payload(
        product_name="Bình giữ nhiệt Atlas T-500", product_category="Bình giữ nhiệt",
        product_subcategory=None, brand="Atlas", model_name="T-500",
        colors=["xanh navy"], materials=["thép không gỉ"],
        distinguishing_features=["nắp vặn", "dung tích 500 ml"], uncertainties=[],
    )
    payload.update(changes)
    return ProductRecognition.model_validate(payload)


def image_result(**changes) -> ProductRecognitionResult:
    result = recognition(**changes)
    keywords = KeywordGenerator().generate(result)
    return ProductRecognitionResult(
        recognition=result, keywords=keywords, image_sha256=IMAGE_SHA,
        search_queries=KeywordGenerator.to_search_queries(keywords),
    )


def video_result(**changes) -> VideoProductRecognitionResult:
    image = image_result(**changes)
    quality = FrameQuality(
        brightness=0.5, dark_fraction=0, clipped_fraction=0,
        sharpness=100, detail_coverage=1, score=0.9,
    )
    return VideoProductRecognitionResult(
        video_sha256=sha256(b"whole-video-not-image").hexdigest(), duration_seconds=2,
        analyzed_frames=(
            AnalyzedVideoFrame(timestamp_seconds=0.1, sha256=OTHER_SHA, width=96, height=64, quality=quality),
            AnalyzedVideoFrame(timestamp_seconds=1, sha256=IMAGE_SHA, width=96, height=64, quality=quality),
        ),
        recognition=image.recognition, keywords=image.keywords,
        search_queries=image.search_queries, elapsed_ms=1,
    )
