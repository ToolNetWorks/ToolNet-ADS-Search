import re
import unicodedata

from backend.app.schemas.ads import NormalizedAd
from backend.app.services.search.schemas import RelevanceScore, SearchAd, SearchMode
from backend.app.utils.text_normalization import normalize_search_text


def normalize_text(value: str | None) -> str:
    return normalize_search_text(value)


def _matching_text(value: str | None, query: str) -> str:
    """Preserve diacritics for accented queries; support unaccented input."""
    canonical_query = unicodedata.normalize("NFC", query.casefold())
    tokens = " ".join(re.findall(r"[^\W_]+", canonical_query))
    if normalize_search_text(canonical_query) == tokens:
        return normalize_search_text(value)
    canonical = unicodedata.normalize("NFC", (value or "").casefold())
    return " ".join(re.findall(r"[^\W_]+", canonical))


def _contains_phrase(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def matches_exact_phrase(ad: NormalizedAd, query: str) -> bool:
    phrase = _matching_text(query, query)
    return any(
        _contains_phrase(_matching_text(text, query), phrase) for text in (ad.title, ad.body)
    )


def score_ad(
    ad: NormalizedAd, query: str, mode: SearchMode = "keyword"
) -> RelevanceScore:
    phrase = _matching_text(query, query)
    terms = set(phrase.split())
    title = _matching_text(ad.title, query)
    body = _matching_text(ad.body, query)
    title_coverage = len(terms & set(title.split())) / len(terms) if terms else 0.0
    body_coverage = len(terms & set(body.split())) / len(terms) if terms else 0.0
    title_phrase = _contains_phrase(title, phrase)
    body_phrase = _contains_phrase(body, phrase)

    # Product names use complete phrases in titles first, then ad copy.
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


def matches_product(ad: NormalizedAd, query: str) -> bool:
    """Match the featured product while allowing a qualifier later in the copy."""
    words = _matching_text(query, query).split()
    if not words:
        return False

    body = ad.body or ""
    opening = tuple(
        _matching_text(value, query)
        for value in (ad.title, body[:200], ad.description)
    )
    terms = set(words)
    missing = terms.difference(" ".join(opening).split())
    if not missing:
        return True
    if len(missing) != 1 or len(terms) < 3:
        return False

    # A later qualifier counts only if the other words form one featured phrase.
    featured_phrase = " ".join(word for word in words if word not in missing)
    if not any(_contains_phrase(field, featured_phrase) for field in opening):
        return False
    return missing.issubset(_matching_text(body, query).split())


def rank_ads(ads: list[NormalizedAd], query: str, mode: SearchMode) -> list[SearchAd]:
    scored = [(ad, score_ad(ad, query, mode)) for ad in ads]
    # Stable ties preserve the provider's order. Ranking is only within this page.
    return [
        SearchAd.model_validate({**ad.model_dump(), "relevance": score})
        for ad, score in sorted(scored, key=lambda pair: -pair[1].total)
    ]
