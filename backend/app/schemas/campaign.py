"""Shared campaign ownership, entitlement, and draft persistence contracts (TASK 13).

Prepared for TASK 15 (User Management / tenant isolation) and TASK 16
(Subscription & Entitlement enforcement). No database table is created before
TASK 15 establishes authoritative ``users`` and ``tenants`` identities.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

CampaignSourceOrigin = Literal[
    "advertisement",
    "creative_group",
    "winning_product",
    "fanpage",
    "domain",
    "manual_product",
]
CampaignDraftStatus = Literal["draft", "archived"]


class CampaignEntitlementSpec(BaseModel):
    """Server-side entitlement snapshot resolved by TASK 16 subscription policy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan_code: str = Field(default="pending_task_16", min_length=1, max_length=64)
    can_use_campaign_builder: bool = True
    can_export_campaign_plan: bool = True
    can_use_competitor_references: bool = True
    max_saved_drafts: int | None = Field(default=None, ge=0, le=100_000)


class CampaignOwnerContext(BaseModel):
    """Mandatory tenant & user ownership boundary resolved by TASK 15 auth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    user_id: UUID
    role: Literal["customer", "admin"] = "customer"
    entitlements: CampaignEntitlementSpec = Field(
        default_factory=CampaignEntitlementSpec
    )


class CampaignDraftSourceRef(BaseModel):
    """Authorized provenance references tracked for revocation/expiry rechecks."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    origin: CampaignSourceOrigin
    advertisement_ids: tuple[UUID, ...] = ()
    creative_group_id: UUID | None = None
    product_group_key: str | None = Field(default=None, min_length=64, max_length=64)
    fanpage_identity: tuple[str, str] | None = None
    registrable_domain: str | None = Field(default=None, min_length=1, max_length=253)
    providers: tuple[str, ...] = ()
    earliest_retention_expires_at: AwareDatetime | None = None

    @field_validator("providers")
    @classmethod
    def normalize_providers(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted({item.strip().casefold() for item in values if item.strip()}))


class CampaignDraftRecord(BaseModel):
    """Tenant-isolated persistence record contract for saved campaign drafts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    draft_id: UUID
    tenant_id: UUID
    owner_user_id: UUID
    version: int = Field(default=1, ge=1)
    status: CampaignDraftStatus = "draft"
    plan_payload: dict[str, Any]
    source_refs: CampaignDraftSourceRef
    copied_from_draft_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class CampaignDraftRepositoryProtocol(Protocol):
    """Repository boundary enforcing tenant and owner isolation on every draft call."""

    async def count_by_owner(self, *, tenant_id: UUID, owner_user_id: UUID) -> int: ...

    async def create(self, record: CampaignDraftRecord) -> CampaignDraftRecord: ...

    async def get_for_owner(
        self, *, draft_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> CampaignDraftRecord | None: ...

    async def list_for_owner(
        self,
        *,
        tenant_id: UUID,
        owner_user_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[CampaignDraftRecord, ...]: ...

    async def update_for_owner(
        self, record: CampaignDraftRecord, *, expected_version: int
    ) -> CampaignDraftRecord: ...

    async def delete_for_owner(
        self, *, draft_id: UUID, tenant_id: UUID, owner_user_id: UUID
    ) -> bool: ...
