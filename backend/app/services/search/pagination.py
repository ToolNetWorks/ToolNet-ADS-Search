import hashlib
import json

from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.search import SearchQuery
from backend.app.services.search.exceptions import InvalidPaginationError
from backend.app.services.search.schemas import (
    PageAdsQuery,
    PaginationState,
)


def query_fingerprint(query: SearchQuery | PageAdsQuery) -> str:
    payload = {"operation": "search" if isinstance(query, SearchQuery) else "page"}
    payload.update(query.model_dump(exclude={"cursor"}))
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_pagination(
    query: SearchQuery | PageAdsQuery,
    state: PaginationState | None,
) -> frozenset[str]:
    if state is None:
        return frozenset()
    if (
        state.query_fingerprint != query_fingerprint(query)
        or state.next_cursor is None
        or state.next_cursor != query.cursor
    ):
        raise InvalidPaginationError()
    return state.seen_library_ids


def unique_ads(
    ads: list[NormalizedAd],
    seen: frozenset[str],
) -> tuple[list[NormalizedAd], frozenset[str]]:
    library_ids = set(seen)
    unique = []
    for ad in ads:
        if ad.library_id in library_ids:
            continue
        library_ids.add(ad.library_id)
        unique.append(ad)
    return unique, frozenset(library_ids)
