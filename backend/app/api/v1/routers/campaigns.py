"""Campaign Builder, Budget Planner, and persistent Draft API routes (TASK 13/15)."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.app.api.v1.deps import (
    ActorEntitlementBundle,
    get_actor_entitlements,
    get_campaign_builder_service,
    get_campaign_draft_service,
    get_current_actor,
)
from backend.app.schemas.auth import AuthenticatedActor
from backend.app.schemas.campaign import CampaignDraftStatus
from backend.app.services.campaign import (
    BudgetPlanRequest,
    BudgetPlanResult,
    CampaignBuilderService,
    CampaignDraft,
    CampaignDraftAccessDeniedError,
    CampaignDraftService,
    CampaignDraftUpdate,
    CampaignExportResult,
    CampaignPlan,
    CampaignPlanInput,
    CustomerProductInput,
)

router = APIRouter(prefix="/campaigns", tags=["campaigns"])


class PlanFromAdRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    advertisement_id: UUID | None = None
    platform: str = "meta"
    library_id: str | None = None
    plan_input: CampaignPlanInput = Field(default_factory=CampaignPlanInput)


class PlanFromGroupRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    group_id: UUID
    plan_input: CampaignPlanInput = Field(default_factory=CampaignPlanInput)


class PlanFromProductKeyRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    product_key: str = Field(min_length=64, max_length=64)
    plan_input: CampaignPlanInput = Field(default_factory=CampaignPlanInput)


class PlanFromFanpageRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str = Field(min_length=1, max_length=255)
    platform: str = "meta"
    plan_input: CampaignPlanInput = Field(default_factory=CampaignPlanInput)


class PlanFromDomainRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    domain_or_url: str = Field(min_length=1, max_length=2048)
    scope: Literal["registrable", "hostname"] = "registrable"
    plan_input: CampaignPlanInput = Field(default_factory=CampaignPlanInput)


class PlanFromManualProductRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    product_input: CustomerProductInput
    plan_input: CampaignPlanInput = Field(default_factory=CampaignPlanInput)


class CreateDraftRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    plan: CampaignPlan
    status: CampaignDraftStatus = "draft"


class PatchDraftRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    expected_version: int = Field(ge=1)
    update: CampaignDraftUpdate


class DuplicateDraftRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    new_plan_name: str | None = Field(default=None, min_length=1, max_length=200)


class DeleteDraftResponse(BaseModel):
    deleted: bool = True


def _require_builder(entitlements: ActorEntitlementBundle, *, competitor: bool = False) -> None:
    if not entitlements.campaign.can_use_campaign_builder:
        raise CampaignDraftAccessDeniedError()
    if competitor and not entitlements.campaign.can_use_competitor_references:
        raise CampaignDraftAccessDeniedError()


@router.post("/plan/budget", response_model=BudgetPlanResult)
async def plan_budget(
    payload: BudgetPlanRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
) -> BudgetPlanResult:
    _ = actor
    _require_builder(entitlements)
    return builder.plan_budget(payload)


@router.post("/plan/from-ad", response_model=CampaignPlan)
async def plan_from_ad(
    payload: PlanFromAdRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
) -> CampaignPlan:
    _ = actor
    _require_builder(entitlements, competitor=True)
    return await builder.build_from_advertisement_id(
        advertisement_id=payload.advertisement_id,
        platform=payload.platform,
        library_id=payload.library_id,
        plan_input=payload.plan_input,
    )


@router.post("/plan/from-creative-group", response_model=CampaignPlan)
async def plan_from_creative_group(
    payload: PlanFromGroupRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
) -> CampaignPlan:
    _ = actor
    _require_builder(entitlements, competitor=True)
    return await builder.build_from_creative_group_id(
        group_id=payload.group_id, plan_input=payload.plan_input
    )


@router.post("/plan/from-winning-product", response_model=CampaignPlan)
async def plan_from_winning_product(
    payload: PlanFromProductKeyRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
) -> CampaignPlan:
    _ = actor
    _require_builder(entitlements, competitor=True)
    return await builder.build_from_winning_product_key(
        product_key=payload.product_key, plan_input=payload.plan_input
    )


@router.post("/plan/from-fanpage", response_model=CampaignPlan)
async def plan_from_fanpage(
    payload: PlanFromFanpageRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
) -> CampaignPlan:
    _ = actor
    _require_builder(entitlements, competitor=True)
    return await builder.build_from_fanpage_lookup(
        payload.query, platform=payload.platform, plan_input=payload.plan_input
    )


@router.post("/plan/from-domain", response_model=CampaignPlan)
async def plan_from_domain(
    payload: PlanFromDomainRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
) -> CampaignPlan:
    _ = actor
    _require_builder(entitlements, competitor=True)
    return await builder.build_from_domain_lookup(
        payload.domain_or_url, scope=payload.scope, plan_input=payload.plan_input
    )


@router.post("/plan/from-product", response_model=CampaignPlan)
async def plan_from_product(
    payload: PlanFromManualProductRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    builder: Annotated[CampaignBuilderService, Depends(get_campaign_builder_service)],
) -> CampaignPlan:
    _ = actor
    _require_builder(entitlements, competitor=False)
    return builder.build_from_product_input(
        payload.product_input, plan_input=payload.plan_input
    )


@router.get("/drafts", response_model=tuple[CampaignDraft, ...])
async def list_drafts(
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[CampaignDraftService, Depends(get_campaign_draft_service)],
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> tuple[CampaignDraft, ...]:
    return await service.list_drafts(
        owner=actor.to_campaign_owner(entitlements.campaign),
        limit=limit,
        offset=offset,
        check_db_revocation=True,
    )


@router.post("/drafts", response_model=CampaignDraft, status_code=201)
async def create_draft(
    payload: CreateDraftRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[CampaignDraftService, Depends(get_campaign_draft_service)],
) -> CampaignDraft:
    return await service.create_draft(
        owner=actor.to_campaign_owner(entitlements.campaign),
        plan=payload.plan,
        status=payload.status,
        check_db_revocation=True,
    )


@router.get("/drafts/{draft_id}", response_model=CampaignDraft)
async def get_draft(
    draft_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[CampaignDraftService, Depends(get_campaign_draft_service)],
) -> CampaignDraft:
    return await service.get_draft(
        owner=actor.to_campaign_owner(entitlements.campaign),
        draft_id=draft_id,
        check_db_revocation=True,
    )


@router.patch("/drafts/{draft_id}", response_model=CampaignDraft)
async def update_draft(
    draft_id: UUID,
    payload: PatchDraftRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[CampaignDraftService, Depends(get_campaign_draft_service)],
) -> CampaignDraft:
    return await service.update_draft(
        owner=actor.to_campaign_owner(entitlements.campaign),
        draft_id=draft_id,
        update=payload.update,
        expected_version=payload.expected_version,
        check_db_revocation=True,
    )


@router.post("/drafts/{draft_id}/duplicate", response_model=CampaignDraft, status_code=201)
async def duplicate_draft(
    draft_id: UUID,
    payload: DuplicateDraftRequest,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[CampaignDraftService, Depends(get_campaign_draft_service)],
) -> CampaignDraft:
    return await service.duplicate_draft(
        owner=actor.to_campaign_owner(entitlements.campaign),
        draft_id=draft_id,
        new_plan_name=payload.new_plan_name,
        check_db_revocation=True,
    )


@router.delete("/drafts/{draft_id}", response_model=DeleteDraftResponse)
async def delete_draft(
    draft_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[CampaignDraftService, Depends(get_campaign_draft_service)],
) -> DeleteDraftResponse:
    await service.delete_draft(
        owner=actor.to_campaign_owner(entitlements.campaign), draft_id=draft_id
    )
    return DeleteDraftResponse(deleted=True)


@router.get("/drafts/{draft_id}/export", response_model=CampaignExportResult)
async def export_draft(
    draft_id: UUID,
    actor: Annotated[AuthenticatedActor, Depends(get_current_actor)],
    entitlements: Annotated[ActorEntitlementBundle, Depends(get_actor_entitlements)],
    service: Annotated[CampaignDraftService, Depends(get_campaign_draft_service)],
    format: Literal["json", "csv"] = "json",
) -> CampaignExportResult:
    return await service.export_draft(
        owner=actor.to_campaign_owner(entitlements.campaign),
        draft_id=draft_id,
        export_format=format,
        check_db_revocation=True,
    )
