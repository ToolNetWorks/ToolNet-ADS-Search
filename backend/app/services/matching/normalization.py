from collections.abc import Mapping

from backend.app.providers.gateway.schemas import NormalizedAd
from backend.app.services.matching.exceptions import MatchingInputError
from backend.app.services.matching.schemas import (
    MatchCandidate,
    Origin,
    ProductProfile,
    VisualFingerprint,
)
from backend.app.services.matching.text import normalize_label
from backend.app.services.media.recognition_schemas import VideoProductRecognitionResult
from backend.app.services.search.schemas import SearchQuery
from backend.app.services.vision.schemas import (
    ProductRecognition,
    ProductRecognitionResult,
)


class ProductProfileNormalizer:
    @staticmethod
    def from_keyword(query: str | SearchQuery) -> ProductProfile:
        request = query if isinstance(query, SearchQuery) else SearchQuery(keyword=query)
        return ProductProfile(origin="keyword", name=request.keyword)

    @staticmethod
    def _recognition(
        recognition: ProductRecognition, origin: Origin,
        visuals: tuple[VisualFingerprint, ...],
    ) -> ProductProfile:
        # Without a primary product, overlay/alternative keywords are not identity.
        if normalize_label(recognition.product_name) is None:
            return ProductProfile(
                origin=origin, visuals=visuals,
                recognition_confidence=recognition.confidence,
                uncertainties=tuple(recognition.uncertainties),
            )
        return ProductProfile(
            origin=origin, name=recognition.product_name,
            brand=recognition.brand, model=recognition.model_name,
            category=recognition.product_category,
            subcategory=recognition.product_subcategory,
            colors=tuple(recognition.colors), materials=tuple(recognition.materials),
            features=tuple(recognition.distinguishing_features), visuals=visuals,
            recognition_confidence=recognition.confidence,
            uncertainties=tuple(recognition.uncertainties),
        )

    def from_image(
        self, result: ProductRecognitionResult, *, perceptual_hash: str | None = None
    ) -> ProductProfile:
        return self._recognition(result.recognition, "image_recognition", (
            VisualFingerprint(sha256=result.image_sha256, perceptual_hash=perceptual_hash),
        ))

    def from_video(
        self, result: VideoProductRecognitionResult, *,
        perceptual_hashes: Mapping[str, str] | None = None,
    ) -> ProductProfile:
        hashes = {} if perceptual_hashes is None else perceptual_hashes
        frame_ids = {frame.sha256 for frame in result.analyzed_frames}
        if set(hashes) - frame_ids:
            raise MatchingInputError()
        return self._recognition(result.recognition, "video_recognition", tuple(
            VisualFingerprint(
                kind="video_frame", sha256=frame.sha256,
                perceptual_hash=hashes.get(frame.sha256),
            )
            for frame in result.analyzed_frames
        ))

    @staticmethod
    def from_ad(
        ad: NormalizedAd, *, evidence: ProductProfile | None = None
    ) -> MatchCandidate:
        base = evidence or ProductProfile(origin="ad_text")
        # Gateway has no product-attribute contract. Ignore arbitrary extra fields,
        # seller/page names, URLs and media URLs. Never fetch or infer attributes.
        texts = tuple(value[:4000] for value in (ad.title, ad.body, ad.description) if value)
        profile = ProductProfile.model_validate({**base.model_dump(), "texts": texts})
        return MatchCandidate(provider=ad.provider, library_id=ad.library_id, profile=profile)
