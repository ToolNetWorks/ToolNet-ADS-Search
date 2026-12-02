"""Customer profile, sessions, and personal data lifecycle routes (TASK 15)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.app.api.v1.deps import (
    get_current_actor,
    get_user_management_service,
)
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.auth import (
    ChangePasswordRequest,
    PersonalDataDeletionSummary,
    PersonalDataExport,
    SessionSummary,
    TenantSummary,
    UserManagementService,
    UserProfileUpdateRequest,
    UserSummary,
)

router = APIRouter(prefix="/users", tags=["users"])


class ProfileResponse(BaseModel):
    user: UserSummary
    tenant: TenantSummary


class PasswordChangeResponse(BaseModel):
    revoked_other_sessions: int


class RevokeSessionResponse(BaseModel):
    revoked: bool


@router.get("/me", response_model=ProfileResponse)
async def get_my_profile(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
) -> ProfileResponse:
    user, tenant = await service.get_profile(actor)
    return ProfileResponse(user=user, tenant=tenant)


@router.patch("/me", response_model=UserSummary)
async def update_my_profile(
    payload: UserProfileUpdateRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
) -> UserSummary:
    return await service.update_profile(actor, payload)


@router.post("/me/change-password", response_model=PasswordChangeResponse)
async def change_my_password(
    payload: ChangePasswordRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
) -> PasswordChangeResponse:
    revoked = await service.change_password(actor, payload)
    return PasswordChangeResponse(revoked_other_sessions=revoked)


@router.get("/me/sessions", response_model=tuple[SessionSummary, ...])
async def list_my_sessions(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
) -> tuple[SessionSummary, ...]:
    return await service.list_sessions(actor)


@router.delete("/me/sessions/{session_id}", response_model=RevokeSessionResponse)
async def revoke_my_session(
    session_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
) -> RevokeSessionResponse:
    return RevokeSessionResponse(revoked=await service.revoke_session(actor, session_id))


@router.get("/me/personal-data", response_model=PersonalDataExport)
async def export_my_personal_data(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
) -> PersonalDataExport:
    return await service.export_personal_data(actor)


@router.delete("/me/personal-data", response_model=PersonalDataDeletionSummary)
async def delete_my_personal_data(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
) -> PersonalDataDeletionSummary:
    return await service.delete_personal_data(actor)
