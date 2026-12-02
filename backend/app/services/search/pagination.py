import base64
import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from backend.app.repositories.ad_search import (
    LocalAdCursorKey,
    LocalAdSearchRow,
    LocalSortDirection,
    LocalSortField,
)
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.search import SearchQuery
from backend.app.services.search.exceptions import InvalidPaginationError
from backend.app.services.search.local_schemas import LocalSearchQuery
from backend.app.services.search.schemas import (
    PageAdsQuery,
    PaginationState,
)

_LOCAL_CURSOR_PREFIX = "local.v1."
_NULLABLE_SORTS: frozenset[LocalSortField] = frozenset(
    {
        "start_date",
        "running_days",
        "duplicate_count",
        "similar_creative_count",
        "burst_index",
        "scaling_score",
        "estimated_spend",
        "estimated_reach",
    }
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


def local_query_fingerprint(query: LocalSearchQuery) -> str:
    """Build deterministic SHA-256 fingerprint over query, filters, and sort order."""

    filters_dump = query.filters.model_dump(mode="json")
    # Internal repository selection used by product grouping must not invalidate a
    # caller's existing `local.v1` cursor for the same public query.
    if filters_dump.get("country") == "ALL":
        filters_dump["country"] = None
    payload: dict[str, Any] = {
        "scope": "local",
        "keyword": query.keyword,
        "mode": query.mode,
        "exact_match": query.exact_match,
        "provider": query.provider,
        "filters": filters_dump,
        "sort_by": query.resolved_sort_by,
        "sort_direction": query.sort_direction,
    }
    if query.discovery_tab is not None:
        payload["discovery_tab"] = query.discovery_tab
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def encode_local_cursor(
    row: LocalAdSearchRow,
    *,
    fingerprint: str,
    sort_by: LocalSortField,
    sort_direction: LocalSortDirection,
) -> str:
    """Encode an opaque local keyset cursor bound to query fingerprint and sort."""

    p_int: int | None = None
    p_date: str | None = None
    p_dt: str | None = None
    is_primary_null = False

    if sort_by == "relevance":
        p_int = 0 if row.relevance_bp is None else row.relevance_bp
    elif sort_by == "running_days":
        if row.running_days is None:
            is_primary_null = True
        else:
            p_int = row.running_days
    elif sort_by == "duplicate_count":
        if row.duplicate_count is None:
            is_primary_null = True
        else:
            p_int = row.duplicate_count
    elif sort_by == "similar_creative_count":
        if row.similar_creative_count is None:
            is_primary_null = True
        else:
            p_int = row.similar_creative_count
    elif sort_by == "burst_index":
        if row.burst_index is None:
            is_primary_null = True
        else:
            p_int = round(row.burst_index * 10_000)
    elif sort_by == "scaling_score":
        if row.scaling_score is None:
            is_primary_null = True
        else:
            p_int = round(row.scaling_score * 10_000)
    elif sort_by in {"estimated_spend", "estimated_reach"}:
        value: Decimal | None = getattr(row, f"{sort_by}_min")
        if value is None:
            is_primary_null = True
        else:
            p_int = int(value * Decimal(1_000_000))
    elif sort_by == "start_date":
        if row.start_date is None:
            is_primary_null = True
        else:
            p_date = row.start_date.isoformat()
    elif sort_by == "first_seen_at":
        p_dt = row.first_seen_at.astimezone(UTC).isoformat()
    else:
        p_dt = row.last_seen_at.astimezone(UTC).isoformat()

    payload = {
        "v": 1,
        "scope": "local",
        "fp": fingerprint,
        "sort": sort_by,
        "dir": sort_direction,
        "is_null": is_primary_null,
        "p_int": p_int,
        "p_date": p_date,
        "p_dt": p_dt,
        "last_seen": row.last_seen_at.astimezone(UTC).isoformat(),
        "id": str(row.id),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{_LOCAL_CURSOR_PREFIX}{encoded}"


def decode_and_validate_local_cursor(
    cursor: str,
    *,
    expected_fingerprint: str,
    sort_by: LocalSortField,
    sort_direction: LocalSortDirection,
) -> LocalAdCursorKey:
    """Validate an opaque local cursor against query fingerprint and sort order."""

    if not cursor.startswith(_LOCAL_CURSOR_PREFIX):
        raise InvalidPaginationError()

    token = cursor.removeprefix(_LOCAL_CURSOR_PREFIX)
    if not token:
        raise InvalidPaginationError()

    try:
        padded = token + ("=" * (-len(token) % 4))
        decoded_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise InvalidPaginationError() from None

    if not isinstance(payload, dict):
        raise InvalidPaginationError()
    if (
        payload.get("v") != 1
        or payload.get("scope") != "local"
        or payload.get("fp") != expected_fingerprint
        or payload.get("sort") != sort_by
        or payload.get("dir") != sort_direction
    ):
        raise InvalidPaginationError()

    is_null = payload.get("is_null")
    if type(is_null) is not bool:
        raise InvalidPaginationError()
    if is_null and sort_by not in _NULLABLE_SORTS:
        raise InvalidPaginationError()

    try:
        ad_id = UUID(str(payload.get("id")))
        last_seen_at = _parse_utc_datetime(payload.get("last_seen"))
    except (ValueError, TypeError):
        raise InvalidPaginationError() from None

    primary_int, primary_date, primary_datetime = _extract_primary_key(
        payload, sort_by=sort_by, is_null=is_null
    )
    return LocalAdCursorKey(
        is_primary_null=is_null,
        last_seen_at=last_seen_at,
        id=ad_id,
        primary_int=primary_int,
        primary_date=primary_date,
        primary_datetime=primary_datetime,
    )


def _extract_primary_key(
    payload: dict[str, Any],
    *,
    sort_by: LocalSortField,
    is_null: bool,
) -> tuple[int | None, date | None, datetime | None]:
    p_int = payload.get("p_int")
    p_date = payload.get("p_date")
    p_dt = payload.get("p_dt")

    if is_null:
        if p_int is not None or p_date is not None or p_dt is not None:
            raise InvalidPaginationError()
        return None, None, None

    if sort_by in {
        "relevance",
        "running_days",
        "duplicate_count",
        "similar_creative_count",
        "burst_index",
        "scaling_score",
        "estimated_spend",
        "estimated_reach",
    }:
        if type(p_int) is not int or p_date is not None or p_dt is not None:
            raise InvalidPaginationError()
        if sort_by in {"burst_index", "scaling_score"} and (
            p_int < 0 or p_int > 1_000_000
        ):
            raise InvalidPaginationError()
        if sort_by in {"estimated_spend", "estimated_reach"} and not 0 <= p_int < 10**24:
            raise InvalidPaginationError()
        return p_int, None, None

    if sort_by == "start_date":
        if not isinstance(p_date, str) or p_int is not None or p_dt is not None:
            raise InvalidPaginationError()
        try:
            return None, date.fromisoformat(p_date), None
        except ValueError:
            raise InvalidPaginationError() from None

    if not isinstance(p_dt, str) or p_int is not None or p_date is not None:
        raise InvalidPaginationError()
    try:
        return None, None, _parse_utc_datetime(p_dt)
    except (ValueError, TypeError):
        raise InvalidPaginationError() from None


def _parse_utc_datetime(raw: Any) -> datetime:
    if not isinstance(raw, str):
        raise TypeError("Expected ISO datetime string.")
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Cursor timestamp must include timezone.")
    return parsed.astimezone(UTC)
