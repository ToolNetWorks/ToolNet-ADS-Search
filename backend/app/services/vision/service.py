from backend.app.core.config import Settings, get_settings
from backend.app.services.vision.client import OpenAICompatibleVisionClient
from backend.app.services.vision.keywords import KeywordGenerator
from backend.app.services.vision.preprocessor import ImagePreprocessor
from backend.app.services.vision.schemas import (
    ImageRecognitionRequest,
    ProductRecognitionResult,
)


class ProductRecognitionService:
    """Preprocess one upload, make one AI request and prepare (not run) searches."""

    def __init__(
        self,
        client: OpenAICompatibleVisionClient | None = None,
        settings: Settings | None = None,
        preprocessor: ImagePreprocessor | None = None,
        keyword_generator: KeywordGenerator | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.preprocessor = preprocessor or ImagePreprocessor(self.settings)
        self.client = client or OpenAICompatibleVisionClient(self.settings)
        self.keyword_generator = keyword_generator or KeywordGenerator()

    async def recognize(
        self,
        upload: ImageRecognitionRequest | bytes,
        *,
        country: str | None = None,
    ) -> ProductRecognitionResult:
        prepared = self.preprocessor.prepare(upload)
        recognition = await self.client.analyze(prepared)
        keywords = self.keyword_generator.generate(recognition)
        search_queries = self.keyword_generator.to_search_queries(
            keywords,
            country=country or self.settings.default_country,
        )
        return ProductRecognitionResult(
            recognition=recognition,
            keywords=keywords,
            image_sha256=prepared.sha256,
            search_queries=search_queries,
        )
