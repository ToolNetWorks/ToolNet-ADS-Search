"""Authenticated Admin Dashboard API routes requiring role == 'admin' (TASK 18)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict

from backend.app.api.v1.deps import get_admin_service, require_admin_actor
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.services.admin import (
    AdminAssignPlanRequest,
    AdminAuditLogEntry,
    AdminCollectorJobSummary,
    AdminOverviewStats,
    AdminPaymentSummary,
    AdminPolicyConfigRequest,
    AdminPolicyConfigSummary,
    AdminService,
    AdminUserStatusUpdate,
    AdminUserSummary,
    AdminWebhookSummary,
    BenchmarkCreateRequest,
    BenchmarkMutationResponse,
    BenchmarkRevokeRequest,
    BenchmarkSummary,
    BenchmarkUpdateRequest,
)
from backend.app.services.collector.retention import RetentionReport
from backend.app.services.subscriptions import (
    SubscriptionPlanCreate,
    SubscriptionPlanSummary,
    SubscriptionPlanUpdate,
    TenantSubscriptionSummary,
)

router = APIRouter(prefix="/admin", tags=["admin"])


class RetentionRunRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    dry_run: bool = True


@router.get("/overview", response_model=AdminOverviewStats)
async def get_admin_overview(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> AdminOverviewStats:
    return await service.get_overview(actor)


@router.get("/users", response_model=tuple[AdminUserSummary, ...])
async def list_admin_users(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
    email_query: str | None = None,
    user_status: str | None = None,
) -> tuple[AdminUserSummary, ...]:
    return await service.list_users(actor, email_query=email_query, status=user_status)


@router.patch("/users/{user_id}/status", response_model=AdminUserSummary)
async def update_admin_user_status(
    user_id: UUID,
    payload: AdminUserStatusUpdate,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> AdminUserSummary:
    return await service.update_user_status(actor, user_id, payload)


@router.get("/plans", response_model=tuple[SubscriptionPlanSummary, ...])
async def list_admin_plans(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> tuple[SubscriptionPlanSummary, ...]:
    return await service.list_all_plans(actor)


@router.post("/plans", response_model=SubscriptionPlanSummary, status_code=status.HTTP_201_CREATED)
async def create_admin_plan(
    payload: SubscriptionPlanCreate,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> SubscriptionPlanSummary:
    return await service.create_plan(actor, payload)


@router.patch("/plans/{plan_code}", response_model=SubscriptionPlanSummary)
async def update_admin_plan(
    plan_code: str,
    payload: SubscriptionPlanUpdate,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> SubscriptionPlanSummary:
    return await service.update_plan(actor, plan_code, payload)


@router.post("/subscriptions/assign", response_model=TenantSubscriptionSummary)
async def assign_tenant_subscription(
    payload: AdminAssignPlanRequest,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> TenantSubscriptionSummary:
    return await service.assign_tenant_plan(actor, payload)


@router.get("/benchmarks", response_model=tuple[BenchmarkSummary, ...])
async def list_admin_benchmarks(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
    include_revoked: bool = True,
    geographic_scope: str | None = Query(default=None, max_length=64),
    industry: str | None = Query(default=None, max_length=120),
    ad_objective: str | None = Query(default=None, max_length=120),
    kind: str | None = Query(default=None, max_length=64),
    platform: str | None = Query(default=None, max_length=32),
) -> tuple[BenchmarkSummary, ...]:
    return await service.list_benchmarks(
        actor,
        include_revoked=include_revoked,
        geographic_scope=geographic_scope,
        industry=industry,
        ad_objective=ad_objective,
        kind=kind,
        platform=platform,
    )


@router.post("/benchmarks", response_model=BenchmarkMutationResponse, status_code=status.HTTP_201_CREATED)
async def create_admin_benchmark(
    payload: BenchmarkCreateRequest,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> BenchmarkMutationResponse:
    return await service.create_benchmark(actor, payload)


@router.patch("/benchmarks/{benchmark_id}", response_model=BenchmarkMutationResponse)
async def update_admin_benchmark(
    benchmark_id: UUID,
    payload: BenchmarkUpdateRequest,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> BenchmarkMutationResponse:
    return await service.update_benchmark(actor, benchmark_id, payload)


@router.post("/benchmarks/{benchmark_id}/revoke", response_model=BenchmarkMutationResponse)
async def revoke_admin_benchmark(
    benchmark_id: UUID,
    payload: BenchmarkRevokeRequest,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> BenchmarkMutationResponse:
    return await service.revoke_benchmark(actor, benchmark_id, payload)


@router.get("/policies", response_model=AdminPolicyConfigSummary)
async def get_admin_policies(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> AdminPolicyConfigSummary:
    return await service.get_policy_config(actor)


@router.put("/policies", response_model=AdminPolicyConfigSummary)
async def update_admin_policies(
    payload: AdminPolicyConfigRequest,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> AdminPolicyConfigSummary:
    return await service.update_policy_config(actor, payload)


@router.get("/payments", response_model=tuple[AdminPaymentSummary, ...])
async def list_admin_payments(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> tuple[AdminPaymentSummary, ...]:
    return await service.list_payments(actor)


@router.get("/webhooks", response_model=tuple[AdminWebhookSummary, ...])
async def list_admin_webhooks(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> tuple[AdminWebhookSummary, ...]:
    return await service.list_webhooks(actor)


@router.get("/collector-jobs", response_model=tuple[AdminCollectorJobSummary, ...])
async def list_admin_collector_jobs(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> tuple[AdminCollectorJobSummary, ...]:
    return await service.list_collector_jobs(actor)


@router.post("/retention/run", response_model=RetentionReport)
async def trigger_admin_retention(
    payload: RetentionRunRequest,
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
) -> RetentionReport:
    return await service.run_retention_cleanup(actor, dry_run=payload.dry_run)


@router.get("/audit-logs", response_model=tuple[AdminAuditLogEntry, ...])
async def list_admin_audit_logs(
    actor: Annotated[AuthenticatedActor, Depends(require_admin_actor)],
    service: Annotated[AdminService, Depends(get_admin_service)],
    limit: int = Query(default=100, ge=1, le=500),
    target_type: str | None = Query(default=None, max_length=64),
    target_id: str | None = Query(default=None, max_length=128),
) -> tuple[AdminAuditLogEntry, ...]:
    return await service.list_audit_logs(
        actor, limit=limit, target_type=target_type, target_id=target_id
    )
