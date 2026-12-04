import re
import unicodedata
from collections.abc import Iterable, Mapping

from backend.app.schemas.ads import NormalizedAd
from backend.app.services.search.schemas import RelevanceScore, SearchAd, SearchMode
from backend.app.utils.text_normalization import (
    dress_query_phrases,
    normalize_search_text,
    product_noun_queries,
)


def normalize_text(value: str | None) -> str:
    return normalize_search_text(value)


def _contains_phrase(text: str, phrase: str) -> bool:
    query_words = _surface_words(phrase)
    text_words = _surface_words(text)
    if not query_words:
        return False
    return any(
        all(
            _token_matches(expected, actual)
            for expected, actual in zip(query_words, text_words[start:])
        )
        for start in range(len(text_words) - len(query_words) + 1)
    )


def _surface_words(value: str) -> list[str]:
    canonical = unicodedata.normalize("NFC", value.casefold())
    return re.findall(r"[^\W_]+", canonical)


def _has_diacritics(value: str) -> bool:
    if "đ" in value.casefold():
        return True
    return any(
        unicodedata.combining(character)
        for character in unicodedata.normalize("NFD", value)
    )


def _token_matches(query: str, source: str) -> bool:
    if query == source:
        return True
    if _has_diacritics(query) and _has_diacritics(source):
        return False
    return normalize_search_text(query) == normalize_search_text(source)


def _string_values(values: object) -> Iterable[str]:
    if isinstance(values, str):
        yield values
        return
    if not isinstance(values, (list, tuple)):
        return
    for value in values:
        if isinstance(value, str):
            yield value


def _variant_values(value: object, key: str) -> Iterable[str]:
    if not isinstance(value, (list, tuple)):
        return
    for variant in value:
        if not isinstance(variant, Mapping):
            continue
        field = variant.get(key)
        if isinstance(field, str):
            yield field


def _unique_values(values: Iterable[str | None]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if value and value.strip()))


def _title_fields(ad: NormalizedAd) -> tuple[str, ...]:
    return _unique_values(
        (
            ad.title,
            *_string_values(ad.creative_titles),
            *_variant_values(ad.creative_variants, "title"),
        )
    )


def _copy_fields(ad: NormalizedAd) -> tuple[str, ...]:
    return _unique_values(
        (
            ad.body,
            ad.description,
            ad.cta_text,
            *_string_values(ad.creative_bodies),
            *_string_values(ad.creative_descriptions),
            *_string_values(ad.creative_captions),
            *_string_values(ad.extra_texts),
            *_variant_values(ad.creative_variants, "body"),
            *_variant_values(ad.creative_variants, "description"),
            *_variant_values(ad.creative_variants, "cta_text"),
        )
    )


def _all_text_fields(ad: NormalizedAd) -> tuple[str, ...]:
    return _unique_values((*_title_fields(ad), *_copy_fields(ad)))


def matches_exact_phrase(ad: NormalizedAd, query: str) -> bool:
    if not normalize_search_text(query):
        return False
    return any(_contains_phrase(text, query) for text in _all_text_fields(ad))


def score_ad(
    ad: NormalizedAd, query: str, mode: SearchMode = "keyword"
) -> RelevanceScore:
    terms = _surface_words(query)
    title_fields = _title_fields(ad)
    copy_fields = _copy_fields(ad)

    def coverage(fields: tuple[str, ...]) -> float:
        if not terms:
            return 0.0
        return max(
            (
                sum(
                    any(_token_matches(term, word) for word in _surface_words(value))
                    for term in terms
                )
                / len(terms)
                for value in fields
            ),
            default=0.0,
        )

    title_coverage = coverage(title_fields)
    body_coverage = coverage(copy_fields)
    title_phrase = any(_contains_phrase(value, query) for value in _title_fields(ad))
    body_phrase = any(_contains_phrase(value, query) for value in _copy_fields(ad))

    product = 0.0
    if mode == "product":
        product = 35 * max(
            (title_coverage + title_phrase) / 2,
            0.75 * (body_coverage + body_phrase) / 2,
        )
    title_score = title_coverage * (25 if mode == "product" else 45)
    body_score = body_coverage * (20 if mode == "product" else 35)
    exact = 20.0 if title_phrase or body_phrase else 0.0
    components = [
        round(value, 4) for value in (product, title_score, body_score, exact)
    ]
    return RelevanceScore(
        total=round(sum(components), 4),
        product_match=components[0],
        title_match=components[1],
        body_match=components[2],
        exact_phrase=components[3],
    )


def _matches_featured_terms(ad: NormalizedAd, query: str) -> bool:
    """Require one complete offered phrase; incidental mentions are not offers."""
    if not normalize_search_text(query):
        return False
    fields = _all_text_fields(ad)
    if any(
        _contains_phrase(line, query)
        for field in fields
        for line in _offer_lines(field)
    ):
        return True

    words = _surface_words(query)
    if len(words) < 2 or normalize_search_text(words[-1]) not in _OFFER_MODIFIERS:
        return False
    featured_phrase = " ".join(words[:-1])
    has_featured_product = any(
        _contains_phrase(line, featured_phrase)
        for field in fields
        for line in _offer_lines(field)
    )
    if not has_featured_product:
        return False
    return any(
        _contains_phrase(line, words[-1])
        for field in _copy_fields(ad)
        for line in _offer_lines(field)
    )


_OFFER_MODIFIERS = frozenset(
    ("nam", "nu", "mini", "bang", "chat", "lieu", "lam", "tu", "vai")
)
_INCIDENTAL_CONTEXT = re.compile(
    r"\b(?:phoi(?: do)?|mix|ket hop|mac|di) (?:voi|cung|kem|trong)\b"
    r"|\bdung (?:cho|vua)\b"
    r"|\b(?:chua|mang theo)\b"
    r"|\bphu hop\b"
    r"|\bhop (?:voi )?quan\b"
    r"|\bai (?:co|nhieu)\b"
    r"|\btuong thich (?:voi|cho)\b"
    r"|\btang kem\b"
)
_COSMETIC_PRODUCT_NAMES = (
    "serum",
    "toner",
    "kem dưỡng",
    "sữa rửa mặt",
    "mặt nạ",
    "son",
    "bộ chăm sóc da",
    "kiềm dầu",
    "ngừa mụn",
)
_COSMETIC_OFFER_INTENT = (
    "mua ngay",
    "mua combo",
    "mua 2",
    "mua 3",
    "khuyến mãi",
    "ưu đãi",
    "giảm giá",
    "đặt hàng",
    "chốt đơn",
    "freeship",
    "inbox",
    "nhắn tin",
    "tư vấn",
    "tham khảo qua từng ảnh",
    "xem nhanh sản phẩm",
    "mời trải nghiệm",
    "ghé trải nghiệm",
)


def _offer_lines(text: str) -> list[str]:
    """Fold Unicode and discard copy after a clear styling/compatibility mention."""
    copy = re.sub(r"https?://\S+", " ", text)
    lines: list[str] = []
    for clause in re.split(r"[.!?;\n]+", copy):
        folded = normalize_search_text(clause)
        incidental = _INCIDENTAL_CONTEXT.search(folded)
        if incidental is not None:
            prefix_word_count = len(folded[: incidental.start()].split())
            surface = _surface_words(clause)[:prefix_word_count]
        else:
            surface = _surface_words(clause)
        if surface:
            lines.append(" ".join(surface))
    return lines


def _offer_in_line(words: list[str], name: str) -> bool:
    terms = _surface_words(name)
    if not terms:
        return False
    for index, word in enumerate(words):
        if not _token_matches(terms[0], word):
            continue
        rest = iter(words[index + 1 : index + len(terms) + 4])
        for expected in terms[1:]:
            actual = next(rest, "")
            while (
                not _token_matches(expected, actual)
                and normalize_search_text(actual) in _OFFER_MODIFIERS
            ):
                actual = next(rest, "")
            if not _token_matches(expected, actual):
                break
        else:
            return True
    return False


def _named_offer_tier(ad: NormalizedAd, names: tuple[str, ...]) -> int:
    best = 0
    for field in _all_text_fields(ad):
        for line in _offer_lines(field):
            words = line.split()
            if _offer_in_line(words, names[0]):
                return 2
            if not best and any(_offer_in_line(words, name) for name in names[1:]):
                best = 1
    return best


def _matches_standalone_jean_listing(ad: NormalizedAd) -> bool:
    """Accept common catalog copy that separates ``quần`` and ``jean`` lines."""
    for field in _all_text_fields(ad):
        lines = _offer_lines(field)
        if not any(
            _contains_phrase(line, "jean") or _contains_phrase(line, "jeans")
            for line in lines
        ):
            continue
        has_pants_evidence = any(
            _contains_phrase(line, "quần")
            or re.search(r"\b\d+quan\b", normalize_search_text(line)) is not None
            for line in lines
        )
        if not has_pants_evidence:
            continue
        if any(
            _contains_phrase(line, intent)
            for line in lines
            for intent in ("mua", "sale", "size", "freeship", "form")
        ):
            return True
        if re.search(r"\b\d+\s*k\b", normalize_search_text(field)):
            return True
    return False


def _matches_dress_offer(ad: NormalizedAd, query: str, phrases: tuple[str, ...]) -> int:
    fields = _all_text_fields(ad)
    qualifiers = _surface_words(query)[len(_surface_words(phrases[0])) :]
    offered_lines = [line for field in fields for line in _offer_lines(field)]
    if not offered_lines:
        return 0
    if any(
        not any(_contains_phrase(line, qualifier) for line in offered_lines)
        for qualifier in qualifiers
    ):
        return 0

    primary = phrases[0]
    if any(_contains_phrase(line, primary) for line in offered_lines):
        return 2
    for phrase in phrases[1:]:
        if any(_contains_phrase(line, phrase) for line in offered_lines):
            return 1
    return 0


def _matches_cosmetic_offer(ad: NormalizedAd) -> bool:
    fields = _all_text_fields(ad)
    if not any(
        _contains_phrase(line, "mỹ phẩm")
        for field in fields
        for line in _offer_lines(field)
    ):
        return False
    if not any(
        _contains_phrase(line, product_name)
        for field in fields
        for line in _offer_lines(field)
        for product_name in _COSMETIC_PRODUCT_NAMES
    ):
        return False
    return any(
        _contains_phrase(line, intent)
        for field in fields
        for line in _offer_lines(field)
        for intent in _COSMETIC_OFFER_INTENT
    )


def product_match_tier(ad: NormalizedAd, query: str) -> int:
    """Direct offer (2), related catalog offer (1), or unrelated (0)."""
    if normalize_search_text(query) == "my pham":
        return 2 if _matches_cosmetic_offer(ad) else 0
    names = product_noun_queries(query)
    if names:
        tier = _named_offer_tier(ad, names)
        if tier:
            return tier
        if normalize_search_text(query).startswith("quan jean"):
            return 1 if _matches_standalone_jean_listing(ad) else 0
        return 0
    phrases = dress_query_phrases(query)
    if phrases:
        return _matches_dress_offer(ad, query, phrases)
    return 2 if _matches_featured_terms(ad, query) else 0


def matches_product(ad: NormalizedAd, query: str) -> bool:
    return product_match_tier(ad, query) > 0


def rank_ads(ads: list[NormalizedAd], query: str, mode: SearchMode) -> list[SearchAd]:
    scored = [
        (ad, product_match_tier(ad, query), score_ad(ad, query, mode)) for ad in ads
    ]
    # Offer evidence ranks ahead of incidental mentions; stable ties keep source order.
    return [
        SearchAd.model_validate({**ad.model_dump(), "relevance": score})
        for ad, _, score in sorted(scored, key=lambda item: (-item[1], -item[2].total))
    ]
