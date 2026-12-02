"""Shared ownership, entitlement, retention, and persistence contracts (TASK 14).

Prepared for TASK 15 (User Management / tenant isolation) and TASK 16
(Subscription & Entitlements). No PostgreSQL table is created until TASK 15
establishes authoritative ``users`` and ``tenants`` tables for foreign keys:
- ``search_history_entries`` (FK ``tenant_id``, ``user_id``, retention_expires_at)
- ``favorite_collections`` (FK ``tenant_id``, ``user_id``, unique normalized name)
- ``favorite_advertisements`` (FK ``tenant_id``, ``user_id``, optional ``advertisement_id``,
  unique ``(tenant_id, user_id, platform, library_id)``)
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from backend.app.utils.text_normalization import normalize_search_text

HistorySearchType = Literal["keyword", "image", "video", "url_reels"]
HistoryExecutionStatus = Literal["completed", "empty", "partial", "failed", "blocked"]
FavoriteCollectionKind = Literal["product", "category", "custom"]

_FORBIDDEN_CREDENTIAL_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "password",
        "secret",
        "token",
        "image_bytes",
        "video_bytes",
        "base64",
    }
)


class UserActivityEntitlementSpec(BaseModel):
    """Configurable server-side limits for history and favorites (TASK 15/16)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_code: str = Field(default="pending_task_16", min_length=1, max_length=64)
    can_use_search_history: bool = True
    can_rerun_history_queries: bool = True
    can_save_favorites: bool = True
    can_manage_collections: bool = True
    history_retention_days: int | None = Field(default=None, ge=1, le=3650)
    max_history_entries: int | None = Field(default=None, ge=0, le=100_000)
    max_saved_favorites: int | None = Field(default=None, ge=0, le=100_000)
    max_collections: int | None = Field(default=None, ge=0, le=10_000)


class UserWorkspaceContext(BaseModel):
    """Mandatory tenant & user ownership boundary resolved by TASK 15 auth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    user_id: UUID
    role: Literal["customer", "admin"] = "customer"
    entitlements: UserActivityEntitlementSpec = Field(
        default_factory=UserActivityEntitlementSpec
    )


class SearchHistoryRecord(BaseModel):
    """Lightweight persisted search history record without raw media or credentials."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    history_id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    search_type: HistorySearchType
    status: HistoryExecutionStatus
    returned_count: int = Field(ge=0)
    searched_at: AwareDatetime
    retention_expires_at: AwareDatetime | None = None
    keyword: str | None = Field(default=None, max_length=250)
    image_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    video_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    source_platform: str | None = Field(default=None, max_length=32)
    source_video_id: str | None = Field(default=None, max_length=128)
    normalized_source_url: str | None = Field(default=None, max_length=1024)
    country: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|ALL)$")
    mode: Literal["keyword", "product", "exact"] = "keyword"
    publisher_platforms: tuple[str, ...] = ()
    selected_filters: dict[str, Any] = Field(default_factory=dict)
    replay_query: dict[str, Any] | None = None
    searchable_text: str = Field(default="", max_length=2000)

    @field_validator("publisher_platforms")
    @classmethod
    def normalize_platforms(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted({item.strip().casefold() for item in values if item.strip()}))

    @model_validator(mode="after")
    def reject_credential_or_blob_fields(self) -> SearchHistoryRecord:
        lowered_keys = {key.casefold() for key in self.selected_filters}
        if self.replay_query:
            lowered_keys |= {key.casefold() for key in self.replay_query}
        if lowered_keys & _FORBIDDEN_CREDENTIAL_KEYS:
            raise ValueError("Search history cannot store raw media bytes or credentials.")
        return self


class FavoriteCollectionRecord(BaseModel):
    """User-owned favorite collection metadata scoped strictly by (tenant_id, owner_user_id)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    collection_id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    name: str = Field(min_length=1, max_length=120)
    normalized_name: str = Field(min_length=1, max_length=120)
    kind: FavoriteCollectionKind = "custom"
    description: str | None = Field(default=None, max_length=500)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @model_validator(mode="after")
    def verify_normalized_name(self) -> FavoriteCollectionRecord:
        expected = normalize_search_text(self.name)
        if not expected:
            raise ValueError("Collection name cannot be blank.")
        if self.normalized_name != expected:
            raise ValueError("normalized_name must match normalized collection name.")
        return self


class FavoriteAdvertisementRecord(BaseModel):
    """Lightweight Saved Ad reference with zero copied ad content or creative URLs.

    Multi-platform advertisements map to a single canonical `(platform, library_id)`
    identity (e.g., `platform="meta"`, `library_id="..."`) deduplicated per owner.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    favorite_id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    advertisement_id: UUID | None = None
    platform: str = Field(default="meta", min_length=1, max_length=32)
    library_id: str = Field(min_length=1, max_length=255)
    collection_ids: tuple[UUID, ...] = ()
    note: str | None = Field(default=None, max_length=2000)
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @field_validator("platform")
    @classmethod
    def normalize_platform(cls, value: str) -> str:
        cleaned = value.strip().casefold()
        if not cleaned:
            raise ValueError("platform must be non-empty")
        return cleaned

    @field_validator("library_id")
    @classmethod
    def normalize_library_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("library_id must be non-empty")
        return cleaned

    @field_validator("collection_ids")
    @classmethod
    def dedup_collections(cls, values: tuple[UUID, ...]) -> tuple[UUID, ...]:
        return tuple(dict.fromkeys(values))


class SearchHistoryRepositoryProtocol(Protocol):
    """Tenant & owner isolated persistence protocol for Search History."""

    async def count_by_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int: ...

    async def add(self, record: SearchHistoryRecord) -> SearchHistoryRecord: ...

    async def get_for_owner(
        self, *, history_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> SearchHistoryRecord | None: ...

    async def list_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
    ) -> tuple[SearchHistoryRecord, ...]: ...

    async def delete_for_owner(
        self, *, history_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool: ...

    async def clear_for_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int: ...

    async def purge_expired(self, *, evaluated_at: datetime) -> int: ...


class FavoritesRepositoryProtocol(Protocol):
    """Tenant & owner isolated persistence protocol for Favorites and Collections."""

    async def count_favorites_by_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> int: ...

    async def get_favorite_for_owner(
        self, *, favorite_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> FavoriteAdvertisementRecord | None: ...

    async def get_favorite_by_identity(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        platform: str,
        library_id: str,
    ) -> FavoriteAdvertisementRecord | None: ...

    async def list_favorites_for_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> tuple[FavoriteAdvertisementRecord, ...]: ...

    async def save_favorite(
        self, record: FavoriteAdvertisementRecord
    ) -> tuple[FavoriteAdvertisementRecord, bool]: ...

    async def update_favorite_for_owner(
        self, record: FavoriteAdvertisementRecord
    ) -> FavoriteAdvertisementRecord: ...

    async def delete_favorite_for_owner(
        self, *, favorite_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool: ...

    async def delete_favorite_by_identity(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        platform: str,
        library_id: str,
    ) -> bool: ...

    async def count_collections_by_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> int: ...

    async def get_collection_for_owner(
        self, *, collection_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> FavoriteCollectionRecord | None: ...

    async def list_collections_for_owner(
        self, *, tenant_id: UUID, owner_user_id: UUID
    ) -> tuple[FavoriteCollectionRecord, ...]: ...

    async def create_collection(
        self, record: FavoriteCollectionRecord
    ) -> FavoriteCollectionRecord: ...

    async def update_collection_for_owner(
        self, record: FavoriteCollectionRecord
    ) -> FavoriteCollectionRecord: ...

    async def delete_collection_for_owner(
        self, *, collection_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool: ...
