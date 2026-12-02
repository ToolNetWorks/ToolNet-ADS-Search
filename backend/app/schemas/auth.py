"""Shared authentication, tenant identity, and RBAC actor contracts (TASK 15)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.campaign import CampaignEntitlementSpec, CampaignOwnerContext
from backend.app.schemas.history_favorites import (
    UserActivityEntitlementSpec,
    UserWorkspaceContext,
)
from backend.app.schemas.media_download import (
    MediaDownloadActorContext,
    MediaDownloadEntitlementSpec,
)

UserRole = Literal["customer", "admin"]
AccountStatus = Literal["active", "suspended", "deleted"]
TenantStatus = Literal["active", "suspended"]


class AuthenticatedActor(BaseModel):
    """Authoritative verified user & tenant identity resolved per HTTP request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    user_id: UUID
    session_id: UUID
    role: UserRole = "customer"
    email: str = Field(min_length=3, max_length=320)
    full_name: str = Field(min_length=1, max_length=120)
    account_status: AccountStatus = "active"
    tenant_status: TenantStatus = "active"

    def to_campaign_owner(
        self, entitlements: CampaignEntitlementSpec | None = None
    ) -> CampaignOwnerContext:
        return CampaignOwnerContext(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            role=self.role,
            entitlements=entitlements or CampaignEntitlementSpec(),
        )

    def to_workspace_context(
        self, entitlements: UserActivityEntitlementSpec | None = None
    ) -> UserWorkspaceContext:
        return UserWorkspaceContext(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            role=self.role,
            entitlements=entitlements or UserActivityEntitlementSpec(),
        )

    def to_media_download_actor(
        self, entitlements: MediaDownloadEntitlementSpec | None = None
    ) -> MediaDownloadActorContext:
        return MediaDownloadActorContext(
            tenant_id=self.tenant_id,
            user_id=self.user_id,
            role=self.role,
            entitlements=entitlements or MediaDownloadEntitlementSpec(),
        )
