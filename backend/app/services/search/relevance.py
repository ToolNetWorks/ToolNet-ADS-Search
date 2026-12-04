import re
import unicodedata

from backend.app.schemas.ads import NormalizedAd
from backend.app.services.search.schemas import RelevanceScore, SearchAd, SearchMode
from backend.app.utils.text_normalization import (
    dress_query_phrases,
    normalize_search_text,
    product_noun_queries,
)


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


def _matches_featured_terms(ad: NormalizedAd, query: str) -> bool:
    """Match the featured product while allowing a qualifier later in the copy."""
    words = _matching_text(query, query).split()
    if not words:
        return False

    body = ad.body or ""
    opening = tuple(
        " ".join(_offer_lines(value or "", query))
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


_OFFER_MODIFIERS = frozenset(("nam", "nữ", "nu", "mini", "bằng", "bang", "chất", "chat", "liệu", "lieu", "làm", "lam", "từ", "tu"))
_INCIDENTAL_CONTEXT = re.compile(
    r"\b(?:phoi (?:voi|cung)|(?:ket hop|mix|mac) (?:voi|cung|kem|trong)"
    r"|dung (?:cho|vua)|tang kem|outfit nao|xoa)\b"
)


def _offer_lines(text: str, query: str) -> list[str]:
    """Keep offered copy before a styling, compatibility or free-gift reference."""
    lines = []
    copy = re.sub(r"https?://\S+", "", text)
    for clause in re.split(r"[.!?;\n]+", copy):
        words = _matching_text(clause, query).split()
        folded = " ".join(normalize_search_text(word) for word in words)
        incidental = _INCIDENTAL_CONTEXT.search(folded)
        if incidental is not None:
            words = words[:len(folded[:incidental.start()].split())]
        if words:
            lines.append(" ".join(words))
    return lines


def _offer_in_line(words: list[str], name: str) -> bool:
    terms = name.split()
    spellings = [(term, normalize_search_text(term)) for term in terms]
    for index, word in enumerate(words):
        if word not in spellings[0]:
            continue
        rest = iter(words[index + 1:index + len(terms) + 4])
        for allowed in spellings[1:]:
            actual = next(rest, "")
            while actual not in allowed and actual in _OFFER_MODIFIERS:
                actual = next(rest, "")
            if actual not in allowed:
                break
        else:
            return True
    return False


def _named_offer_tier(ad: NormalizedAd, names: tuple[str, ...]) -> int:
    # An unaccented query can match an unaccented spelling of a known product
    # noun, but a different accented source word (e.g. “vì”) is still different.
    best = 0
    for field in (ad.title, ad.description, ad.body):
        for line in _offer_lines(field or "", names[0]):
            words = line.split()
            if _offer_in_line(words, names[0]):
                return 2
            if not best and any(_offer_in_line(words, name) for name in names[1:]):
                best = 1
    return best


def product_match_tier(ad: NormalizedAd, query: str) -> int:
    """Direct offer (2), related catalog offer (1), or unrelated (0)."""
    names = product_noun_queries(query)
    if names:
        return _named_offer_tier(ad, names)
    phrases = dress_query_phrases(query)
    if not phrases:
        return 2 if _matches_featured_terms(ad, query) else 0

    body = ad.body or ""
    qualifiers = set(_matching_text(query, query).split()) - set(phrases[0].split())
    fields = (ad.title or "", ad.description or "", body)
    full = _matching_text(" ".join(fields), query)
    if not qualifiers.issubset(full.split()):
        return 0

    def offers(text: str, phrase: str) -> bool:
        for copy in _offer_lines(text, query):
            if not _contains_phrase(copy, phrase):
                continue
            return True
        return False

    opening = "\n".join((fields[0], fields[1], body[:200]))
    if offers(opening, phrases[0]):
        return 2
    if any(offers(opening, phrase) for phrase in phrases[1:]):
        return 1
    # A shop link and its product description share a paragraph in a catalog.
    for paragraph in re.split(r"\n\s*\n", body):
        if not re.search(r"https?://\S+[^\S\n]*\n", paragraph):
            continue
        if any(offers(paragraph, phrase) for phrase in phrases):
            return 1
    return 0


def matches_product(ad: NormalizedAd, query: str) -> bool:
    return product_match_tier(ad, query) > 0


def rank_ads(ads: list[NormalizedAd], query: str, mode: SearchMode) -> list[SearchAd]:
    scored = [(ad, score_ad(ad, query, mode)) for ad in ads]
    # Stable ties preserve the provider's order. Ranking is only within this page.
    return [
        SearchAd.model_validate({**ad.model_dump(), "relevance": score})
        for ad, score in sorted(scored, key=lambda pair: -pair[1].total)
    ]
