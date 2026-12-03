"""Authentication API router (TASK 15)."""

from __future__ import annotations

import secrets
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel

from backend.app.api.v1.auth_cookies import (
    auth_cookie_names,
    auth_surface,
    clear_auth_cookies,
    set_auth_cookies,
    set_csrf_cookie,
)
from backend.app.api.v1.deps import (
    extract_client_meta,
    get_auth_service,
)
from backend.app.core.exceptions import AuthenticationError
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.auth import (
    AuthResponse,
    AuthService,
    InsufficientRoleError,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
    SessionRevokedError,
    TenantSummary,
    UserSummary,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class LogoutResponse(BaseModel):
    revoked_sessions: int


class AuthSessionResponse(BaseModel):
    user: UserSummary
    tenant: TenantSummary
    session_id: UUID
    expires_in_seconds: int


_REFRESH_TOKEN_TTL_SECONDS = 14 * 24 * 60 * 60


def _session_response(auth: AuthResponse) -> AuthSessionResponse:
    return AuthSessionResponse(
        user=auth.user,
        tenant=auth.tenant,
        session_id=auth.session_id,
        expires_in_seconds=auth.tokens.expires_in_seconds,
    )


@router.get("/csrf")
async def issue_csrf_token(request: Request, response: Response) -> dict[str, str]:
    surface = auth_surface(request)
    cookie_name = auth_cookie_names(surface).csrf
    token = request.cookies.get(cookie_name)
    if token is None or len(token) < 32:
        token = secrets.token_urlsafe(32)
    set_csrf_cookie(response, surface=surface, token=token)
    return {"csrf_token": token}


@router.post("/register", response_model=AuthSessionResponse, status_code=status.HTTP_201_CREATED)
async def register_customer(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthSessionResponse:
    if auth_surface(request) != "customer":
        raise InsufficientRoleError()
    user_agent, client_ip = extract_client_meta(request)
    auth = await auth_service.register(
        payload, user_agent=user_agent, client_ip=client_ip
    )
    set_auth_cookies(
        response,
        surface="customer",
        access_token=auth.tokens.access_token,
        refresh_token=auth.tokens.refresh_token,
        access_max_age=auth.tokens.expires_in_seconds,
        refresh_max_age=_REFRESH_TOKEN_TTL_SECONDS,
    )
    return _session_response(auth)


@router.post("/login", response_model=AuthSessionResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthSessionResponse:
    user_agent, client_ip = extract_client_meta(request)
    auth = await auth_service.login(payload, user_agent=user_agent, client_ip=client_ip)
    surface = auth_surface(request)
    if surface == "admin" and auth.user.role != "admin":
        actor = await auth_service.authenticate_access_token(auth.tokens.access_token)
        await auth_service.logout(actor)
        raise InsufficientRoleError()

    set_auth_cookies(
        response,
        surface=surface,
        access_token=auth.tokens.access_token,
        refresh_token=auth.tokens.refresh_token,
        access_max_age=auth.tokens.expires_in_seconds,
        refresh_max_age=_REFRESH_TOKEN_TTL_SECONDS,
    )
    return _session_response(auth)


@router.post("/refresh", response_model=AuthSessionResponse)
async def refresh_tokens(
    request: Request,
    response: Response,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> AuthSessionResponse:
    surface = auth_surface(request)
    refresh_token = request.cookies.get(auth_cookie_names(surface).refresh)
    if not refresh_token:
        raise SessionRevokedError()
    auth = await auth_service.refresh(RefreshTokenRequest(refresh_token=refresh_token))
    set_auth_cookies(
        response,
        surface=surface,
        access_token=auth.tokens.access_token,
        refresh_token=auth.tokens.refresh_token,
        access_max_age=auth.tokens.expires_in_seconds,
        refresh_max_age=_REFRESH_TOKEN_TTL_SECONDS,
    )
    return _session_response(auth)


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    request: Request,
    response: Response,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    payload: LogoutRequest | None = None,
) -> LogoutResponse:
    surface = auth_surface(request)
    cookies = auth_cookie_names(surface)
    access_token = request.cookies.get(cookies.access)
    refresh_token = request.cookies.get(cookies.refresh)
    revoke_all = payload.revoke_all if payload is not None else False
    count = 0

    if access_token:
        try:
            actor: AuthenticatedActor | None = await auth_service.authenticate_access_token(
                access_token
            )
        except AuthenticationError:
            actor = None
        if actor is not None:
            count = await auth_service.logout(actor, revoke_all=revoke_all)

    if count == 0 and refresh_token:
        count = await auth_service.logout_with_refresh_token(
            refresh_token, revoke_all=revoke_all
        )

    clear_auth_cookies(response, surface=surface)
    return LogoutResponse(revoked_sessions=count)
