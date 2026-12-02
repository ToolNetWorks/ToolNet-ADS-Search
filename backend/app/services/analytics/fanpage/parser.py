"""Offline parser for Facebook Fanpage URLs, numeric/string Page IDs, and names."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

from backend.app.services.analytics.fanpage.exceptions import InvalidFanpageQueryError
from backend.app.utils.text_normalization import normalize_search_text

_NUMERIC_ID_RE = re.compile(r"^\d{5,30}$")
_TRAILING_ID_RE = re.compile(r"(?:^|-)(\d{5,30})$")
_URI_SCHEME_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_ALLOWED_FACEBOOK_HOSTS = frozenset(
    {
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
        "mbasic.facebook.com",
        "web.facebook.com",
        "fb.com",
        "www.fb.com",
    }
)
_NON_FANPAGE_ROOT_SEGMENTS = frozenset(
    {
        "l.php",
        "sharer.php",
        "share.php",
        "login",
        "watch",
        "reel",
        "reels",
        "stories",
        "marketplace",
        "events",
        "groups",
        "help",
        "privacy",
        "policies",
    }
)


@dataclass(frozen=True)
class ParsedFanpageInput:
    """Structured offline parse result for Page ID, Facebook URL, or Fanpage name."""

    raw_query: str
    page_id_hint: str | None
    candidate_urls: tuple[str, ...]
    name_query_normalized: str
    is_url_input: bool


def parse_fanpage_lookup_input(raw_input: str) -> ParsedFanpageInput:
    """Parse raw Page ID, Facebook Fanpage URL, or name without network requests."""

    if not isinstance(raw_input, str) or not raw_input.strip():
        raise InvalidFanpageQueryError()

    cleaned = raw_input.strip()
    if any(ord(ch) < 32 for ch in cleaned):
        raise InvalidFanpageQueryError()

    lower = cleaned.casefold()
    looks_like_url = "://" in cleaned or lower.startswith(
        (
            "facebook.com/",
            "www.facebook.com/",
            "m.facebook.com/",
            "mbasic.facebook.com/",
            "web.facebook.com/",
            "fb.com/",
            "www.fb.com/",
        )
    )
    if looks_like_url:
        return _parse_facebook_fanpage_url(cleaned)
    if _URI_SCHEME_PREFIX_RE.match(cleaned) and " " not in cleaned:
        raise InvalidFanpageQueryError()

    if _NUMERIC_ID_RE.fullmatch(cleaned):
        return ParsedFanpageInput(
            raw_query=cleaned,
            page_id_hint=cleaned,
            candidate_urls=(),
            name_query_normalized="",
            is_url_input=False,
        )

    norm_name = normalize_search_text(cleaned)
    if not norm_name:
        raise InvalidFanpageQueryError()

    # Preserve string Page ID exact matching if caller passes non-numeric ID with no spaces.
    page_id_hint = cleaned if " " not in cleaned and len(cleaned) <= 255 else None
    return ParsedFanpageInput(
        raw_query=cleaned,
        page_id_hint=page_id_hint,
        candidate_urls=(),
        name_query_normalized=norm_name,
        is_url_input=False,
    )


def _parse_facebook_fanpage_url(raw_url: str) -> ParsedFanpageInput:
    candidate = raw_url if "://" in raw_url else f"https://{raw_url}"
    try:
        parts = urlsplit(candidate)
    except ValueError:
        raise InvalidFanpageQueryError() from None

    if parts.scheme.casefold() not in {"http", "https"}:
        raise InvalidFanpageQueryError()
    if parts.username is not None or parts.password is not None:
        raise InvalidFanpageQueryError()

    host = (parts.hostname or "").casefold().rstrip(".")
    if host not in _ALLOWED_FACEBOOK_HOSTS:
        raise InvalidFanpageQueryError()

    qs = parse_qs(parts.query)
    segments = [unquote(seg).strip() for seg in parts.path.split("/") if seg.strip()]

    # 1. /profile.php?id=100064839201234
    if segments and segments[0].casefold() == "profile.php":
        id_vals = qs.get("id", [])
        if id_vals and _NUMERIC_ID_RE.fullmatch(id_vals[0].strip()):
            pid = id_vals[0].strip()
            return ParsedFanpageInput(
                raw_query=raw_url,
                page_id_hint=pid,
                candidate_urls=(f"https://www.facebook.com/{pid}", f"https://www.facebook.com/{pid}/"),
                name_query_normalized="",
                is_url_input=True,
            )
        raise InvalidFanpageQueryError()

    # 2. /ads/library/?view_all_page_id=100064839201234
    if len(segments) >= 2 and segments[0].casefold() == "ads" and segments[1].casefold() == "library":
        view_ids = qs.get("view_all_page_id", [])
        if view_ids and _NUMERIC_ID_RE.fullmatch(view_ids[0].strip()):
            pid = view_ids[0].strip()
            return ParsedFanpageInput(
                raw_query=raw_url,
                page_id_hint=pid,
                candidate_urls=(f"https://www.facebook.com/{pid}", f"https://www.facebook.com/{pid}/"),
                name_query_normalized="",
                is_url_input=True,
            )
        raise InvalidFanpageQueryError()

    if not segments:
        raise InvalidFanpageQueryError()

    first = segments[0].casefold()
    if first in _NON_FANPAGE_ROOT_SEGMENTS:
        raise InvalidFanpageQueryError()

    # 3. /pages/<Name>/<ID> or /p/<Name>-<ID>
    if first == "pages" and len(segments) >= 3:
        tail = segments[-1]
        name_slug = normalize_search_text(segments[-2].replace("-", " "))
        if _NUMERIC_ID_RE.fullmatch(tail):
            return ParsedFanpageInput(
                raw_query=raw_url,
                page_id_hint=tail,
                candidate_urls=_slug_url_variants(tail),
                name_query_normalized=name_slug,
                is_url_input=True,
            )
    if first == "p" and len(segments) >= 2:
        match = _TRAILING_ID_RE.search(segments[1])
        slug_name = normalize_search_text(segments[1].replace("-", " "))
        if match:
            pid = match.group(1)
            return ParsedFanpageInput(
                raw_query=raw_url,
                page_id_hint=pid,
                candidate_urls=_slug_url_variants(segments[1]) + _slug_url_variants(pid),
                name_query_normalized=slug_name,
                is_url_input=True,
            )

    # 4. /<page_id> or /<slug>
    root_seg = segments[0]
    if _NUMERIC_ID_RE.fullmatch(root_seg):
        return ParsedFanpageInput(
            raw_query=raw_url,
            page_id_hint=root_seg,
            candidate_urls=_slug_url_variants(root_seg),
            name_query_normalized="",
            is_url_input=True,
        )

    slug_clean = root_seg.strip()
    if not slug_clean:
        raise InvalidFanpageQueryError()

    slug_as_name = normalize_search_text(re.sub(r"[-_.]+", " ", slug_clean))
    return ParsedFanpageInput(
        raw_query=raw_url,
        page_id_hint=None,
        candidate_urls=_slug_url_variants(slug_clean),
        name_query_normalized=slug_as_name,
        is_url_input=True,
    )


def _slug_url_variants(segment: str) -> tuple[str, ...]:
    trimmed = segment.strip("/")
    variants = []
    for base in ("https://www.facebook.com", "https://facebook.com", "https://m.facebook.com"):
        for suffix in (f"/{trimmed}", f"/{trimmed}/"):
            variants.append(f"{base}{suffix}")
        low = trimmed.casefold()
        if low != trimmed:
            for suffix in (f"/{low}", f"/{low}/"):
                variants.append(f"{base}{suffix}")
    return tuple(dict.fromkeys(variants))
