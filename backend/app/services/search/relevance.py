import re
import unicodedata

from backend.app.providers.gateway.schemas import NormalizedAd
from backend.app.services.search.schemas import RelevanceScore, SearchAd, SearchMode


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value.casefold()).replace("đ", "d")
    unaccented = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", unaccented))


def _contains_phrase(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def matches_exact_phrase(ad: NormalizedAd, query: str) -> bool:
    phrase = normalize_text(query)
    return any(
        _contains_phrase(normalize_text(text), phrase) for text in (ad.title, ad.body)
    )


def score_ad(
    ad: NormalizedAd, query: str, mode: SearchMode = "keyword"
) -> RelevanceScore:
    phrase = normalize_text(query)
    terms = set(phrase.split())
    title = normalize_text(ad.title)
    body = normalize_text(ad.body)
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


def rank_ads(ads: list[NormalizedAd], query: str, mode: SearchMode) -> list[SearchAd]:
    scored = [(ad, score_ad(ad, query, mode)) for ad in ads]
    # Stable ties preserve the provider's order. Ranking is only within this page.
    return [
        SearchAd.model_validate({**ad.model_dump(), "relevance": score})
        for ad, score in sorted(scored, key=lambda pair: -pair[1].total)
    ]
