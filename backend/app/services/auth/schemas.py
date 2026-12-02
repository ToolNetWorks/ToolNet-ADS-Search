"""Authentication, session, profile, and GDPR-style personal data schemas (TASK 15)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from backend.app.schemas.auth import AccountStatus, TenantStatus, UserRole


class RegisterRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=8, max_length=128, repr=False)
    full_name: str = Field(min_length=1, max_length=120)
    workspace_name: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("email")
    @classmethod
    def validate_email_shape(cls, value: str) -> str:
        cleaned = value.strip().casefold()
        local, sep, domain = cleaned.partition("@")
        if not sep or not local or "." not in domain or " " in cleaned:
            raise ValueError("Invalid email address")
        return cleaned


class LoginRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=1, max_length=128, repr=False)

    @field_validator("email")
    @classmethod
    def clean_email(cls, value: str) -> str:
        return value.strip().casefold()


class RefreshTokenRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    refresh_token: str = Field(min_length=16, max_length=512, repr=False)


class LogoutRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    revoke_all: bool = False


class UserProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    full_name: str = Field(min_length=1, max_length=120)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    current_password: str = Field(min_length=1, max_length=128, repr=False)
    new_password: str = Field(min_length=8, max_length=128, repr=False)


class UserSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: UUID
    tenant_id: UUID
    email: str
    full_name: str
    role: UserRole
    status: AccountStatus
    last_login_at: AwareDatetime | None = None
    created_at: AwareDatetime


class TenantSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: UUID
    name: str
    slug: str
    status: TenantStatus
    created_at: AwareDatetime


class SessionSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    session_id: UUID
    user_agent: str | None = None
    last_seen_at: AwareDatetime
    expires_at: AwareDatetime
    is_current: bool = False


class TokenPairResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    token_type: str = "Bearer"
    access_token: str = Field(repr=False)
    expires_in_seconds: int = Field(ge=60)
    refresh_token: str = Field(repr=False)


class AuthResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    user: UserSummary
    tenant: TenantSummary
    tokens: TokenPairResponse
    session_id: UUID


class PersonalDataExport(BaseModel):
    """Customer personal data export package excluding secrets and hashes."""

    model_config = ConfigDict(frozen=True)

    exported_at: AwareDatetime
    user: UserSummary
    tenant: TenantSummary
    active_session_count: int = Field(ge=0)
    search_history: tuple[dict[str, Any], ...] = ()
    favorite_collections: tuple[dict[str, Any], ...] = ()
    favorites: tuple[dict[str, Any], ...] = ()
    campaign_drafts: tuple[dict[str, Any], ...] = ()


class PersonalDataDeletionSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    deleted_at: AwareDatetime
    user_id: UUID
    tenant_id: UUID
    search_history_deleted: int = Field(ge=0)
    favorites_deleted: int = Field(ge=0)
    collections_deleted: int = Field(ge=0)
    campaign_drafts_deleted: int = Field(ge=0)
    sessions_deleted: int = Field(ge=0)
