"""Domain schemas and keyset cursor contracts for Search History & Favorites (TASK 14)."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from backend.app.schemas.history_favorites import (
    FavoriteCollectionKind,
    HistoryExecutionStatus,
    HistorySearchType,
)
from backend.app.schemas.search import SearchQuery
from backend.app.services.history_favorites.exceptions import (
    FavoriteInvalidInputError,
    HistoryInvalidQueryError,
)
from backend.app.services.media.downloads.schemas import AdDownloadCapabilities
from backend.app.services.search.local_schemas import (
    LocalAdStatus,
    LocalFirstSearchResponse,
    LocalSearchAd,
)
from backend.app.services.search.schemas import SearchResponse

FavoriteSortField = Literal[
    "saved_at",
    "last_seen_at",
    "start_date",
    "running_days",
    "burst_index",
    "scaling_score",
    "estimated_spend",
    "estimated_reach",
    "duplicate_count",
]
SortDirection = Literal["asc", "desc"]


def encode_keyset_cursor(prefix: str, payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{prefix}{token}"


def decode_keyset_cursor(
    cursor: str,
    *,
    prefix: str,
    expected_fingerprint: str,
    error_cls: type[Exception],
) -> dict[str, Any]:
    if not isinstance(cursor, str) or not cursor.startswith(prefix):
        raise error_cls()
    token = cursor.removeprefix(prefix)
    if not token or len(token) > 2048:
        raise error_cls()
    padded = token + "=" * (-len(token) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
    except (ValueError, TypeError, UnicodeDecodeError):
        raise error_cls() from None
    if (
        not isinstance(payload, dict)
        or payload.get("fp") != expected_fingerprint
        or not isinstance(payload.get("id"), str)
    ):
        raise error_cls()
    return payload


def stable_fingerprint(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# -------------------- Search History Schemas --------------------


class RecordSearchHistoryInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    search_type: HistorySearchType
    status: HistoryExecutionStatus = "completed"
    returned_count: int = Field(default=0, ge=0)
    keyword: str | None = Field(default=None, max_length=250)
    image_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    video_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_platform: str | None = Field(default=None, max_length=32)
    source_video_id: str | None = Field(default=None, max_length=128)
    source_url: str | None = Field(default=None, max_length=2048)
    country: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|ALL)$")
    mode: Literal["keyword", "product", "exact"] = "keyword"
    publisher_platforms: tuple[str, ...] = ()
    selected_filters: dict[str, Any] = Field(default_factory=dict)
    replay_query: SearchQuery | None = None

    @field_validator("country", mode="before")
    @classmethod
    def normalize_country(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or None
        return value


class SearchHistoryItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    history_id: UUID
    search_type: HistorySearchType
    status: HistoryExecutionStatus
    returned_count: int = Field(ge=0)
    searched_at: AwareDatetime
    retention_expires_at: AwareDatetime | None = None
    keyword: str | None = None
    image_sha256: str | None = None
    video_sha256: str | None = None
    source_platform: str | None = None
    source_video_id: str | None = None
    normalized_source_url: str | None = None
    country: str | None = None
    mode: Literal["keyword", "product", "exact"] = "keyword"
    publisher_platforms: tuple[str, ...] = ()
    selected_filters: dict[str, Any] = Field(default_factory=dict)
    has_replay_query: bool = False


class SearchHistoryQuery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    keyword: str | None = Field(default=None, max_length=250)
    search_type: HistorySearchType | None = None
    status: HistoryExecutionStatus | None = None
    publisher_platform: str | None = Field(default=None, max_length=32)
    searched_from: datetime | None = None
    searched_to: datetime | None = None
    page_size: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=2048)


class SearchHistoryPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: tuple[SearchHistoryItem, ...]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: str | None = None
    api_requests_made: Literal[0] = 0
    ai_requests_made: Literal[0] = 0


class HistoryRerunResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    history_entry: SearchHistoryItem
    replayed_query: SearchQuery
    search_source: Literal["local_search", "local_first", "search_service"]
    response: SearchResponse | LocalFirstSearchResponse
    ai_requests_made: Literal[0] = 0


def decode_history_cursor(cursor: str, expected_fingerprint: str) -> dict[str, Any]:
    return decode_keyset_cursor(
        cursor,
        prefix="hist.v1.",
        expected_fingerprint=expected_fingerprint,
        error_cls=HistoryInvalidQueryError,
    )


# -------------------- Favorites & Collections Schemas --------------------


class FavoriteCollectionCreate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    kind: FavoriteCollectionKind = "custom"
    description: str | None = Field(default=None, max_length=500)


class FavoriteCollectionUpdate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: FavoriteCollectionKind | None = None
    description: str | None = Field(default=None, max_length=500)


class FavoriteCollectionSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    collection_id: UUID
    name: str
    kind: FavoriteCollectionKind
    description: str | None = None
    item_count: int = Field(ge=0)
    created_at: AwareDatetime
    updated_at: AwareDatetime


class FavoriteCollectionPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: tuple[FavoriteCollectionSummary, ...]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: str | None = None


class SaveFavoriteInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: str = Field(default="meta", min_length=1, max_length=32)
    library_id: str = Field(min_length=1, max_length=255)
    advertisement_id: UUID | None = None
    collection_ids: tuple[UUID, ...] = ()
    note: str | None = Field(default=None, max_length=2000)

    @field_validator("platform")
    @classmethod
    def clean_platform(cls, value: str) -> str:
        cleaned = value.strip().casefold()
        if not cleaned:
            raise ValueError("platform must be non-empty")
        return cleaned

    @field_validator("library_id")
    @classmethod
    def clean_library_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("library_id must be non-empty")
        return cleaned


class FavoritesQuery(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    keyword: str | None = Field(default=None, max_length=250)
    collection_id: UUID | None = None
    platform: str | None = Field(default=None, max_length=32)
    publisher_platforms: tuple[str, ...] = ()
    media_type: Literal["all", "image", "video"] = "all"
    status: LocalAdStatus | Literal["all"] = "all"
    country_code: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|ALL)$")
    has_note: bool | None = None
    include_revoked: bool = False
    sort_by: FavoriteSortField = "saved_at"
    sort_direction: SortDirection = "desc"
    page_size: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=2048)

    @field_validator("country_code", mode="before")
    @classmethod
    def normalize_country(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or None
        return value


class HydratedFavoriteItem(BaseModel):
    """Saved Ad combining user personal metadata with live policy-checked ad intelligence."""

    model_config = ConfigDict(frozen=True)

    favorite_id: UUID
    advertisement_id: UUID | None = None
    platform: str
    library_id: str
    collection_ids: tuple[UUID, ...] = ()
    note: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    is_revoked_or_expired: bool = False
    redaction_reason: str | None = None
    ad: LocalSearchAd | None = None
    download_capabilities: AdDownloadCapabilities | None = None


class SaveFavoriteResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    item: HydratedFavoriteItem
    created: bool


class FavoritesPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: tuple[HydratedFavoriteItem, ...]
    returned_count: int = Field(ge=0)
    has_more: bool
    next_cursor: str | None = None
    api_requests_made: Literal[0] = 0
    ai_requests_made: Literal[0] = 0


def decode_favorite_cursor(cursor: str, expected_fingerprint: str) -> dict[str, Any]:
    return decode_keyset_cursor(
        cursor,
        prefix="fav.v1.",
        expected_fingerprint=expected_fingerprint,
        error_cls=FavoriteInvalidInputError,
    )
