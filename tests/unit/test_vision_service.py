import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.services.search.relevance import normalize_text
from backend.app.services.search.schemas import SearchQuery
from backend.app.services.vision import (
    ImageRecognitionRequest,
    OpenAICompatibleVisionClient,
    ProductRecognitionService,
)
from backend.app.services.vision.exceptions import VisionImageProcessingError
from backend.app.services.vision.keywords import KeywordGenerator
from backend.app.services.vision.schemas import ProductRecognition
from tests.fixtures.vision import make_image, openai_response, recognition_payload


def vision_settings(**overrides):
    return Settings(
        _env_file=None,
        default_country="VN",
        vision_api_base_url="https://vision.test/v1",
        vision_api_key="offline-test-key",
        vision_model="offline-test-model",
        vision_live_requests_enabled=False,
        **overrides,
    )


@pytest.mark.asyncio
async def test_recognition_generates_searchquery_objects_without_ads_requests():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=openai_response())

    config = vision_settings()
    client = OpenAICompatibleVisionClient(config, httpx.MockTransport(handler))
    service = ProductRecognitionService(client=client, settings=config)
    result = await service.recognize(
        ImageRecognitionRequest(image=make_image(), filename="product.jpg")
    )

    assert len(calls) == 1
    assert result.recognition.brand is None
    assert result.recognition.model_name is None
    assert result.image_sha256
    assert result.keywords.primary_keyword == "dép sandal nam quai ngang"
    assert len(result.keywords.alternative_keywords_vi) <= 5
    assert len(result.keywords.alternative_keywords_en) <= 5
    assert all(isinstance(query, SearchQuery) for query in result.search_queries)
    assert all(
        query.mode == "product" and query.country == "VN"
        for query in result.search_queries
    )
    assert result.search_queries[0].keyword == result.keywords.primary_keyword
    assert calls[0].url.host == "vision.test"


@pytest.mark.asyncio
async def test_invalid_upload_is_rejected_before_ai_request():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=openai_response())

    config = vision_settings()
    client = OpenAICompatibleVisionClient(config, httpx.MockTransport(handler))
    service = ProductRecognitionService(client=client, settings=config)
    with pytest.raises(VisionImageProcessingError):
        await service.recognize(b"https://example.test/not-a-local-image")
    assert calls == []


def recognition(**changes):
    return ProductRecognition.model_validate({**recognition_payload(), **changes})


def test_keywords_prioritize_product_brand_and_visible_features():
    output = KeywordGenerator().generate(
        recognition(
            product_name="Giày chạy bộ nam",
            product_category="Giày dép",
            product_subcategory="Giày chạy bộ",
            brand="Adidas",
            primary_keyword="Giày chạy bộ nam",
            alternative_keywords_vi=["giày chạy bộ nam", "giày thể thao đế êm"],
            alternative_keywords_en=["adidas men's running shoes", "running shoes"],
        )
    )
    assert output.primary_keyword == "Giày chạy bộ nam"
    assert output.alternative_keywords_vi[0] == "Adidas Giày chạy bộ nam"
    all_keywords = [
        output.primary_keyword,
        *output.alternative_keywords_vi,
        *output.alternative_keywords_en,
    ]
    normalized = [" ".join(item.lower().split()) for item in all_keywords]
    assert len(normalized) == len(set(normalized))
    assert "Adidas Giày chạy bộ nam" in output.alternative_keywords_vi
    assert len(output.alternative_keywords_vi) <= 5
    assert len(output.alternative_keywords_en) <= 5


def test_keywords_remove_generic_duplicates_and_cap_each_language():
    output = KeywordGenerator().generate(
        recognition(
            product_name="Sản phẩm",
            product_category="Fashion",
            product_subcategory=None,
            primary_keyword="Best new",
            alternative_keywords_vi=["Dép sandal nam quai ngang"] * 8,
            alternative_keywords_en=["men slide sandals"] * 8,
            brand=None,
            distinguishing_features=[],
        )
    )
    assert output.primary_keyword is None
    assert output.alternative_keywords_vi == ["Dép sandal nam quai ngang"]
    assert output.alternative_keywords_en == ["men slide sandals"]


def test_unknown_brand_model_and_material_are_not_fabricated_in_keywords():
    value = recognition(
        brand=None,
        model_name=None,
        materials=[],
        primary_keyword=None,
        alternative_keywords_vi=[],
        alternative_keywords_en=[],
        product_name="Sandal nam quai ngang",
        product_category="Dép",
        product_subcategory=None,
        distinguishing_features=[],
    )
    result = KeywordGenerator().generate(value)
    assert result.primary_keyword == "Sandal nam quai ngang"
    assert "None" not in repr(result)
    assert "unknown" not in repr(result).lower()


def test_search_query_conversion_returns_current_search_schemas_only():
    generator = KeywordGenerator()
    suggestions = generator.generate(recognition())
    queries = generator.to_search_queries(suggestions, country="vn")
    assert queries
    assert all(isinstance(query, SearchQuery) for query in queries)
    assert all(query.country == "VN" for query in queries)
    assert all(query.mode == "product" for query in queries)
    assert all(1 <= len(query.keyword) <= 250 for query in queries)
    assert len(queries) <= 11


def test_search_query_conversion_deduplicates_accent_insensitive_keywords():
    suggestions = KeywordGenerator().generate(
        recognition(
            primary_keyword="Dép sandal nam",
            alternative_keywords_vi=["dep sandal nam", "DÉP SANDAL NAM"],
            alternative_keywords_en=["dep sandal nam", "mens slide sandals"],
        )
    )
    queries = KeywordGenerator.to_search_queries(suggestions)
    canonical = [normalize_text(query.keyword) for query in queries]
    assert len(canonical) == len(set(canonical))
