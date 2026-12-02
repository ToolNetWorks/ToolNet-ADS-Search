"""Authentication API router (TASK 15)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel

from backend.app.api.v1.deps import (
    extract_client_meta,
    get_auth_service,
    get_current_actor,
)
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.auth import (
    AuthResponse,
    AuthService,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class LogoutResponse(BaseModel):
    revoked_sessions: int


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def register_customer(
    payload: RegisterRequest,
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthResponse:
    user_agent, client_ip = extract_client_meta(request)
    return await auth_service.register(
        payload, user_agent=user_agent, client_ip=client_ip
    )


@router.post("/login", response_model=AuthResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthResponse:
    user_agent, client_ip = extract_client_meta(request)
    return await auth_service.login(payload, user_agent=user_agent, client_ip=client_ip)


@router.post("/refresh", response_model=AuthResponse)
async def refresh_tokens(
    payload: RefreshTokenRequest,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthResponse:
    return await auth_service.refresh(payload)


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    payload: LogoutRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> LogoutResponse:
    count = await auth_service.logout(actor, revoke_all=payload.revoke_all)
    return LogoutResponse(revoked_sessions=count)
