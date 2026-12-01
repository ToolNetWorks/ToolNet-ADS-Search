import re
import unicodedata

from backend.app.services.search.relevance import normalize_text
from backend.app.services.search.schemas import SearchQuery
from backend.app.services.vision.schemas import (
    KeywordSuggestions,
    ProductRecognition,
)

_GENERIC_PHRASES = {
    "product",
    "item",
    "goods",
    "unknown",
    "not sure",
    "n a",
    "san pham",
    "hang hoa",
    "do vat",
    "khong ro",
    "fashion",
    "thoi trang",
}
_GENERIC_ONLY_TERMS = {"new", "moi", "hot", "dep", "beautiful", "best", "tot"}


def _clean_keyword(value: str | None) -> str | None:
    if value is None:
        return None
    value = unicodedata.normalize("NFKC", value)
    value = " ".join(re.findall(r"[^\W_]+", value, flags=re.UNICODE)).strip()
    if not value or len(value) > 200:
        return None
    canonical = normalize_text(value)
    tokens = canonical.split()
    if canonical in _GENERIC_PHRASES:
        return None
    if not tokens or all(token in _GENERIC_ONLY_TERMS for token in tokens):
        return None
    if canonical in {"shoe", "shoes", "footwear", "giay", "dep", "bag", "tui"}:
        return None
    return value


def _canonical(value: str) -> str:
    return normalize_text(value)


class KeywordGenerator:
    MAX_ALTERNATIVES = 5

    def generate(self, result: ProductRecognition) -> KeywordSuggestions:
        product = _clean_keyword(result.product_name)
        category = _clean_keyword(result.product_subcategory) or _clean_keyword(
            result.product_category
        )
        brand = _clean_keyword(result.brand)
        evidence = [
            keyword
            for item in result.distinguishing_features
            if (keyword := _clean_keyword(item)) is not None
        ]
        verified_product = _compose(brand, product)
        primary = _clean_keyword(result.primary_keyword)
        if primary is None:
            primary = (
                verified_product
                or _compose(product, category)
                or _compose(category, *evidence[:1])
            )

        seen = {_canonical(primary)} if primary else set()
        vi_candidates = [
            verified_product,
            _compose(product, category),
            *(_compose(product, item) for item in evidence),
            *(_clean_keyword(value) for value in result.alternative_keywords_vi),
        ]
        en_candidates = [
            *(_clean_keyword(value) for value in result.alternative_keywords_en),
        ]
        vi = _unique(vi_candidates, seen)
        en = _unique(en_candidates, seen)
        return KeywordSuggestions(
            primary_keyword=primary,
            alternative_keywords_vi=vi[: self.MAX_ALTERNATIVES],
            alternative_keywords_en=en[: self.MAX_ALTERNATIVES],
        )

    @staticmethod
    def to_search_queries(
        suggestions: KeywordSuggestions,
        *,
        country: str = "VN",
        provider: str = "toolzerhub",
    ) -> list[SearchQuery]:
        candidates = [
            suggestions.primary_keyword,
            *suggestions.alternative_keywords_vi,
            *suggestions.alternative_keywords_en,
        ]
        unique = _unique(candidates, set())
        return [
            SearchQuery(
                keyword=keyword,
                country=country,
                provider=provider,
                mode="product",
            )
            for keyword in unique[: 1 + 2 * KeywordGenerator.MAX_ALTERNATIVES]
        ]


def _compose(*parts: str | None) -> str | None:
    cleaned = [_clean_keyword(part) for part in parts if part]
    result = _clean_keyword(" ".join(part for part in cleaned if part))
    return result


def _unique(candidates: list[str | None], seen: set[str]) -> list[str]:
    results = []
    for candidate in candidates:
        cleaned = _clean_keyword(candidate)
        if cleaned is None:
            continue
        canonical = _canonical(cleaned)
        if canonical in seen:
            continue
        seen.add(canonical)
        results.append(cleaned)
    return results
