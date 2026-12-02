"""SourcePolicyRegistry extraction, authorization, and revocation redaction (TASK 13)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from backend.app.repositories.campaign import (
    AuthorizedCampaignAdRow,
    AuthorizedSourceStatus,
)
from backend.app.repositories.source_policy import INVALID_PERMISSION_STATUSES
from backend.app.schemas.analytics import AdAnalytics
from backend.app.schemas.campaign import CampaignDraftSourceRef, CampaignSourceOrigin
from backend.app.schemas.metrics import SourceMetric
from backend.app.services.analytics.domain.schemas import (
    DomainAnalysisResult,
    DomainSummary,
)
from backend.app.services.analytics.duplicate.schemas import CreativeGroupSnapshot
from backend.app.services.analytics.estimation import BenchmarkRegistry
from backend.app.services.analytics.fanpage.schemas import (
    FanpageAnalysisResult,
    FanpageSummary,
)
from backend.app.services.campaign.exceptions import CampaignSourceUnauthorizedError
from backend.app.services.campaign.planner import calculate_budget_plan
from backend.app.services.campaign.schemas import (
    AdGroupAllocationOverride,
    BudgetPlanRequest,
    CampaignPlan,
    CreativeFormat,
    CreativeReference,
    EvidenceReferenceRecord,
    ManualSimulationAssumptions,
    ReferenceAdCopy,
)
from backend.app.services.campaign.templates import build_campaign_template
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.discovery.winning import WinningProduct
from backend.app.services.matching.schemas import ProductProfile
from backend.app.services.search.local_schemas import LocalSearchAd
from backend.app.services.search.schemas import AnalyzedAd


@dataclass(frozen=True)
class ExtractedCampaignContext:
    """Authorized public references and analytics extracted from a source input."""

    origin: CampaignSourceOrigin
    source_refs: CampaignDraftSourceRef
    creative_references: tuple[CreativeReference, ...]
    reference_ad_copy: tuple[ReferenceAdCopy, ...]
    evidence_references: tuple[EvidenceReferenceRecord, ...]
    suggested_country_code: str | None
    suggested_creative_format: CreativeFormat | None
    product_profile: ProductProfile | None
    reference_analytics: AdAnalytics | None
    reference_evidence: tuple[SourceMetric, ...]
    retention_expires_at: datetime | None
    suggested_industry: str | None = None
    suggested_platform: str | None = None
    suggested_publisher_platforms: tuple[str, ...] = ()
    extra_assumptions: tuple[str, ...] = ()
    extra_limitations: tuple[str, ...] = ()


def ensure_provider_authorized(
    *,
    provider: str,
    country_code: str | None,
    policy_registry: SourcePolicyRegistry,
) -> tuple[bool, str]:
    """Fail closed unless provider has durable storable authorization for country."""

    policy = policy_registry.get(provider)
    if policy.storage_right != "storable":
        raise CampaignSourceUnauthorizedError()
    if policy.permission_status.casefold() in INVALID_PERMISSION_STATUSES:
        raise CampaignSourceUnauthorizedError()
    if (
        country_code is not None
        and country_code != "ALL"
        and policy.allowed_countries is not None
        and country_code.upper() not in policy.allowed_countries
    ):
        raise CampaignSourceUnauthorizedError()
    return policy.allow_creative_urls, policy.permission_status


def extract_from_ad_dto(
    ad: AnalyzedAd | LocalSearchAd,
    *,
    policy_registry: SourcePolicyRegistry,
    evaluated_at: datetime,
) -> ExtractedCampaignContext:
    """Extract authorized public references from a SearchAd / AnalyzedAd / LocalSearchAd."""

    now = evaluated_at.astimezone(UTC)
    country = ad.country_code if isinstance(ad, LocalSearchAd) else None
    providers = (
        tuple(ad.providers)
        if isinstance(ad, LocalSearchAd) and ad.providers
        else (ad.provider,)
    )
    allow_urls_all = True
    perm_statuses: list[str] = []
    for prov in providers:
        allow_urls, perm_status = ensure_provider_authorized(
            provider=prov, country_code=country, policy_registry=policy_registry
        )
        allow_urls_all = allow_urls_all and allow_urls
        perm_statuses.append(perm_status)

    expires_at = ad.analytics.expires_at
    if expires_at is not None and expires_at <= now:
        raise CampaignSourceUnauthorizedError()

    creatives = tuple(
        CreativeReference(
            provider=ad.provider,
            library_id=ad.library_id,
            media_type=item.type,
            media_url=item.url if allow_urls_all else None,
            thumbnail_url=item.thumbnail_url if allow_urls_all else None,
            creative_group_id=ad.creative_group_id
            if isinstance(ad, LocalSearchAd)
            else None,
            url_withheld_reason=None
            if allow_urls_all
            else "creative_urls_disallowed_by_source_policy",
        )
        for item in ad.media
    )
    copy_ref = ReferenceAdCopy(
        provider=ad.provider,
        library_id=ad.library_id,
        page_id=ad.page_id,
        page_name=ad.page_name,
        title=ad.title,
        body=ad.body,
        description=ad.description,
        cta_text=ad.cta_text,
        landing_url=ad.landing_url,
        observed_at=ad.last_seen_at if isinstance(ad, LocalSearchAd) else None,
        expires_at=expires_at,
        permission_status=perm_statuses[0] if perm_statuses else "verified",
    )
    ev_refs = [
        EvidenceReferenceRecord(
            reference_type="advertisement",
            reference_id=f"{ad.provider}:{ad.library_id}",
            provider=ad.provider,
            expires_at=expires_at,
            detail="Authorized public advertisement reference; private targeting/budget unknown.",
        )
    ]
    for ev in ad.analytics.evidence:
        ev_refs.append(
            EvidenceReferenceRecord(
                reference_type="metric_evidence",
                reference_id=ev,
                provider=ad.provider,
                expires_at=expires_at,
            )
        )
    source_metrics = tuple(
        SourceMetric.model_validate(item.model_dump(exclude={"status", "reason_codes"}))
        for item in ad.analytics.source_metrics
        if item.status == "AVAILABLE"
    )
    creative_format = _infer_creative_format([item.type for item in ad.media])
    suggested_industry = ad.category if isinstance(ad, LocalSearchAd) and ad.category else None
    suggested_platform = ad.platform if isinstance(ad, LocalSearchAd) and ad.platform else None
    suggested_pubs = (
        tuple(p.strip().casefold() for p in ad.platforms if p and p.strip())
        if isinstance(ad, LocalSearchAd) and ad.platforms
        else ()
    )
    return ExtractedCampaignContext(
        origin="advertisement",
        source_refs=CampaignDraftSourceRef(
            origin="advertisement",
            providers=providers,
            earliest_retention_expires_at=expires_at,
        ),
        creative_references=creatives,
        reference_ad_copy=(copy_ref,),
        evidence_references=tuple(ev_refs),
        suggested_country_code=country,
        suggested_creative_format=creative_format,
        product_profile=None,
        reference_analytics=ad.analytics,
        reference_evidence=source_metrics,
        retention_expires_at=expires_at,
        suggested_industry=suggested_industry,
        suggested_platform=suggested_platform,
        suggested_publisher_platforms=suggested_pubs,
        extra_limitations=(
            "Public advertisement reference only; competitor Campaign, Ad Set, targeting, and configured budget are unknown.",
        ),
    )


def extract_from_ad_rows(
    *,
    origin: CampaignSourceOrigin,
    ads: Sequence[AuthorizedCampaignAdRow],
    policy_registry: SourcePolicyRegistry,
    evaluated_at: datetime,
    creative_group_id: UUID | None = None,
    product_group_key: str | None = None,
    product_profile: ProductProfile | None = None,
    fanpage_identity: tuple[str, str] | None = None,
    registrable_domain: str | None = None,
    extra_evidence_refs: Sequence[EvidenceReferenceRecord] = (),
    extra_limitations: Sequence[str] = (),
) -> ExtractedCampaignContext:
    """Extract authorized references from already policy-checked database ad rows."""

    now = evaluated_at.astimezone(UTC)
    if not ads and origin in {"advertisement", "creative_group", "winning_product"}:
        raise CampaignSourceUnauthorizedError()

    all_providers: set[str] = set()
    expiries: list[datetime] = []
    creatives: list[CreativeReference] = []
    copies: list[ReferenceAdCopy] = []
    ev_refs: list[EvidenceReferenceRecord] = list(extra_evidence_refs)
    media_types: list[str] = []
    chosen_analytics: AdAnalytics | None = None
    chosen_evidence: tuple[SourceMetric, ...] = ()
    suggested_country: str | None = None
    suggested_industry: str | None = product_profile.category if product_profile is not None else None
    suggested_platform: str | None = None
    suggested_pub_platforms: list[str] = []

    for row in ads:
        providers = row.providers or ()
        if not providers:
            raise CampaignSourceUnauthorizedError()
        if (
            row.earliest_retention_expires_at is not None
            and row.earliest_retention_expires_at <= now
        ):
            raise CampaignSourceUnauthorizedError()
        for prov in providers:
            ensure_provider_authorized(
                provider=prov,
                country_code=row.country_code,
                policy_registry=policy_registry,
            )
            all_providers.add(prov)
        if row.earliest_retention_expires_at is not None:
            expiries.append(row.earliest_retention_expires_at)
        if suggested_country is None and row.country_code is not None:
            suggested_country = row.country_code
        if suggested_industry is None and row.category:
            suggested_industry = row.category
        if suggested_platform is None and row.platform:
            suggested_platform = row.platform
        for pub in row.publisher_platforms:
            clean_pub = pub.strip().casefold()
            if clean_pub and clean_pub not in suggested_pub_platforms:
                suggested_pub_platforms.append(clean_pub)

        for creative in row.creatives:
            policy = policy_registry.get(creative.source_provider)
            allow_url = (
                policy.storage_right == "storable"
                and policy.allow_creative_urls
                and creative.media_url_kind in {"public", "cdn_signed"}
                and creative.media_url is not None
            )
            mtype = (
                creative.media_type
                if creative.media_type in {"image", "video"}
                else "unknown"
            )
            if mtype != "unknown":
                media_types.append(mtype)
            creatives.append(
                CreativeReference(
                    provider=creative.source_provider,
                    library_id=row.library_id,
                    creative_id=creative.id,
                    media_type=mtype,  # type: ignore[arg-type]
                    media_url=creative.media_url if allow_url else None,
                    thumbnail_url=creative.thumbnail_url if allow_url else None,
                    sha256=creative.sha256,
                    perceptual_hash=creative.perceptual_hash,
                    creative_group_id=row.creative_group_id or creative_group_id,
                    permission_reference=policy.permission_reference,
                    url_withheld_reason=None
                    if allow_url
                    else "creative_urls_disallowed_or_non_public",
                )
            )

        primary_provider = min(providers)
        copies.append(
            ReferenceAdCopy(
                provider=primary_provider,
                library_id=row.library_id,
                page_id=row.page_id,
                page_name=row.page_name,
                title=row.title,
                body=row.body,
                description=row.description,
                cta_text=row.cta,
                landing_url=row.landing_url,
                observed_at=row.last_seen_at,
                expires_at=row.earliest_retention_expires_at,
                permission_status=policy_registry.get(primary_provider).permission_status,
            )
        )
        ev_refs.append(
            EvidenceReferenceRecord(
                reference_type="advertisement",
                reference_id=str(row.advertisement_id),
                provider=primary_provider,
                expires_at=row.earliest_retention_expires_at,
                detail=f"library_id={row.library_id}",
            )
        )
        if chosen_analytics is None and row.analytics_payload is not None:
            parsed_analytics = AdAnalytics.model_validate(row.analytics_payload)
            if (
                parsed_analytics.expires_at is None
                or parsed_analytics.expires_at > now
            ):
                chosen_analytics = parsed_analytics
        if not chosen_evidence and row.metric_evidence_payloads:
            chosen_evidence = tuple(
                SourceMetric.model_validate(payload)
                for payload in row.metric_evidence_payloads
            )

    earliest_expiry = min(expiries) if expiries else None
    return ExtractedCampaignContext(
        origin=origin,
        source_refs=CampaignDraftSourceRef(
            origin=origin,
            advertisement_ids=tuple(row.advertisement_id for row in ads),
            creative_group_id=creative_group_id,
            product_group_key=product_group_key,
            fanpage_identity=fanpage_identity,
            registrable_domain=registrable_domain,
            providers=tuple(sorted(all_providers)),
            earliest_retention_expires_at=earliest_expiry,
        ),
        creative_references=tuple(creatives[:20]),
        reference_ad_copy=tuple(copies[:10]),
        evidence_references=tuple(ev_refs[:30]),
        suggested_country_code=suggested_country,
        suggested_creative_format=_infer_creative_format(media_types),
        product_profile=product_profile,
        reference_analytics=chosen_analytics,
        reference_evidence=chosen_evidence,
        retention_expires_at=earliest_expiry,
        suggested_industry=suggested_industry,
        suggested_platform=suggested_platform,
        suggested_publisher_platforms=tuple(suggested_pub_platforms),
        extra_limitations=tuple(extra_limitations),
    )


def extract_from_creative_group_dto(
    group: CreativeGroupSnapshot,
    *,
    sample_ads: Sequence[LocalSearchAd] = (),
    policy_registry: SourcePolicyRegistry,
    evaluated_at: datetime,
) -> ExtractedCampaignContext:
    """Extract authorized references from a CreativeGroupSnapshot DTO."""

    now = evaluated_at.astimezone(UTC)
    if len(group.members) < 2:
        raise CampaignSourceUnauthorizedError()

    sub_contexts = [
        extract_from_ad_dto(ad, policy_registry=policy_registry, evaluated_at=now)
        for ad in sample_ads
    ]
    providers = sorted(
        {p for ctx in sub_contexts for p in ctx.source_refs.providers}
    )
    expiries = [
        ctx.retention_expires_at
        for ctx in sub_contexts
        if ctx.retention_expires_at is not None
    ]
    creatives = [c for ctx in sub_contexts for c in ctx.creative_references]
    if not creatives and (group.representative_sha256 or group.representative_perceptual_hash):
        creatives.append(
            CreativeReference(
                provider=providers[0] if providers else "authorized_local_warehouse",
                media_type=group.media_type if group.media_type in {"image", "video"} else "unknown",  # type: ignore[arg-type]
                sha256=group.representative_sha256,
                perceptual_hash=group.representative_perceptual_hash,
                creative_group_id=group.group_id,
                url_withheld_reason="fingerprint_reference_only",
            )
        )
    ev_refs = [
        EvidenceReferenceRecord(
            reference_type="creative_group",
            reference_id=str(group.group_id or group.group_key),
            detail=f"{group.classification}; observed_ads={group.statistics.group_ad_count}",
        )
    ]
    for ctx in sub_contexts:
        ev_refs.extend(ctx.evidence_references)

    chosen_analytics = next(
        (
            ctx.reference_analytics
            for ctx in sub_contexts
            if ctx.reference_analytics is not None
            and ctx.reference_analytics.data_quality != "INSUFFICIENT_DATA"
        ),
        None,
    )
    chosen_evidence = next(
        (ctx.reference_evidence for ctx in sub_contexts if ctx.reference_evidence),
        (),
    )
    fmt: CreativeFormat | None = (
        group.media_type  # type: ignore[assignment]
        if group.media_type in {"image", "video", "mixed"}
        else None
    )
    return ExtractedCampaignContext(
        origin="creative_group",
        source_refs=CampaignDraftSourceRef(
            origin="creative_group",
            creative_group_id=group.group_id,
            providers=tuple(providers),
            earliest_retention_expires_at=min(expiries) if expiries else None,
        ),
        creative_references=tuple(creatives[:20]),
        reference_ad_copy=tuple(c for ctx in sub_contexts for c in ctx.reference_ad_copy)[:10],
        evidence_references=tuple(ev_refs[:30]),
        suggested_country_code=next(
            (ctx.suggested_country_code for ctx in sub_contexts if ctx.suggested_country_code),
            None,
        ),
        suggested_creative_format=fmt,
        product_profile=None,
        reference_analytics=chosen_analytics,
        reference_evidence=chosen_evidence,
        retention_expires_at=min(expiries) if expiries else None,
        extra_limitations=(
            "Creative group reflects observed authorized local ads only; never proves Ad Set count or competitor budget.",
        ),
    )


def extract_from_winning_product_dto(
    product: WinningProduct,
    *,
    policy_registry: SourcePolicyRegistry,
    evaluated_at: datetime,
) -> ExtractedCampaignContext:
    """Extract authorized references from a WinningProduct DTO (TASK 12)."""

    now = evaluated_at.astimezone(UTC)
    if product.data_coverage == "insufficient_data" and not product.representative_ads:
        raise CampaignSourceUnauthorizedError()

    sub_contexts = [
        extract_from_ad_dto(ad, policy_registry=policy_registry, evaluated_at=now)
        for ad in product.representative_ads
    ]
    providers = sorted(
        {p for ctx in sub_contexts for p in ctx.source_refs.providers}
    )
    if product.representative_ads and not providers:
        raise CampaignSourceUnauthorizedError()

    expiries = [
        ctx.retention_expires_at
        for ctx in sub_contexts
        if ctx.retention_expires_at is not None
    ]
    if product.analytics.expires_at is not None:
        if product.analytics.expires_at <= now:
            raise CampaignSourceUnauthorizedError()
        expiries.append(product.analytics.expires_at)

    ev_refs = [
        EvidenceReferenceRecord(
            reference_type="winning_product",
            reference_id=product.product_group_id,
            detail=f"observed_ads={product.observed_ads}; coverage={product.data_coverage}",
        )
    ]
    for ctx in sub_contexts:
        ev_refs.extend(ctx.evidence_references)

    chosen_analytics = (
        product.analytics
        if product.analytics.data_quality != "INSUFFICIENT_DATA"
        else next(
            (
                ctx.reference_analytics
                for ctx in sub_contexts
                if ctx.reference_analytics is not None
                and ctx.reference_analytics.data_quality != "INSUFFICIENT_DATA"
            ),
            None,
        )
    )
    chosen_evidence = tuple(
        SourceMetric.model_validate(item.model_dump(exclude={"status", "reason_codes"}))
        for item in product.analytics.source_metrics
        if item.status == "AVAILABLE"
    ) or next((ctx.reference_evidence for ctx in sub_contexts if ctx.reference_evidence), ())

    return ExtractedCampaignContext(
        origin="winning_product",
        source_refs=CampaignDraftSourceRef(
            origin="winning_product",
            product_group_key=product.product_group_id
            if len(product.product_group_id) == 64
            else None,
            providers=tuple(providers),
            earliest_retention_expires_at=min(expiries) if expiries else None,
        ),
        creative_references=tuple(
            c for ctx in sub_contexts for c in ctx.creative_references
        )[:20],
        reference_ad_copy=tuple(
            c for ctx in sub_contexts for c in ctx.reference_ad_copy
        )[:10],
        evidence_references=tuple(ev_refs[:30]),
        suggested_country_code=next(
            (ctx.suggested_country_code for ctx in sub_contexts if ctx.suggested_country_code),
            None,
        ),
        suggested_creative_format=next(
            (
                ctx.suggested_creative_format
                for ctx in sub_contexts
                if ctx.suggested_creative_format is not None
            ),
            None,
        ),
        product_profile=product.profile,
        reference_analytics=chosen_analytics,
        reference_evidence=chosen_evidence,
        retention_expires_at=min(expiries) if expiries else None,
        suggested_industry=product.profile.category if product.profile is not None else next((ctx.suggested_industry for ctx in sub_contexts if ctx.suggested_industry), None),
        suggested_platform=next((ctx.suggested_platform for ctx in sub_contexts if ctx.suggested_platform), None),
        suggested_publisher_platforms=tuple(dict.fromkeys(p for ctx in sub_contexts for p in ctx.suggested_publisher_platforms)),
        extra_limitations=(
            "Winning Product signal reflects observed local ad activity only; never guarantees sales, profit, or ROAS.",
        ),
    )


def extract_from_fanpage_dto(
    fanpage: FanpageSummary | FanpageAnalysisResult,
    *,
    sample_ads: Sequence[LocalSearchAd] = (),
    policy_registry: SourcePolicyRegistry,
    evaluated_at: datetime,
) -> ExtractedCampaignContext:
    """Extract authorized public references from a Fanpage analyzer summary."""

    now = evaluated_at.astimezone(UTC)
    sub_contexts = [
        extract_from_ad_dto(ad, policy_registry=policy_registry, evaluated_at=now)
        for ad in sample_ads
    ]
    providers = sorted({p for ctx in sub_contexts for p in ctx.source_refs.providers})
    expiries = [
        ctx.retention_expires_at
        for ctx in sub_contexts
        if ctx.retention_expires_at is not None
    ]
    ev_refs = [
        EvidenceReferenceRecord(
            reference_type="fanpage",
            reference_id=f"{fanpage.platform}:{fanpage.page_id}",
            detail=f"observed_ads={fanpage.total_observed_ads}; public page reference only",
        )
    ]
    for ctx in sub_contexts:
        ev_refs.extend(ctx.evidence_references)

    return ExtractedCampaignContext(
        origin="fanpage",
        source_refs=CampaignDraftSourceRef(
            origin="fanpage",
            fanpage_identity=(fanpage.platform, fanpage.page_id),
            providers=tuple(providers),
            earliest_retention_expires_at=min(expiries) if expiries else None,
        ),
        creative_references=tuple(
            c for ctx in sub_contexts for c in ctx.creative_references
        )[:20],
        reference_ad_copy=tuple(
            c for ctx in sub_contexts for c in ctx.reference_ad_copy
        )[:10],
        evidence_references=tuple(ev_refs[:30]),
        suggested_country_code=next(
            (ctx.suggested_country_code for ctx in sub_contexts if ctx.suggested_country_code),
            None,
        ),
        suggested_creative_format=next(
            (
                ctx.suggested_creative_format
                for ctx in sub_contexts
                if ctx.suggested_creative_format is not None
            ),
            None,
        ),
        product_profile=None,
        reference_analytics=next(
            (
                ctx.reference_analytics
                for ctx in sub_contexts
                if ctx.reference_analytics is not None
                and ctx.reference_analytics.data_quality != "INSUFFICIENT_DATA"
            ),
            None,
        ),
        reference_evidence=next(
            (ctx.reference_evidence for ctx in sub_contexts if ctx.reference_evidence),
            (),
        ),
        retention_expires_at=min(expiries) if expiries else None,
        extra_limitations=(
            "Public Fanpage observations only; never accesses competitor private targeting, Ad Sets, or budgets.",
        ),
    )


def extract_from_domain_dto(
    domain: DomainSummary | DomainAnalysisResult,
    *,
    sample_ads: Sequence[LocalSearchAd] = (),
    policy_registry: SourcePolicyRegistry,
    evaluated_at: datetime,
) -> ExtractedCampaignContext:
    """Extract authorized public references from a Domain analyzer summary."""

    now = evaluated_at.astimezone(UTC)
    sub_contexts = [
        extract_from_ad_dto(ad, policy_registry=policy_registry, evaluated_at=now)
        for ad in sample_ads
    ]
    providers = sorted({p for ctx in sub_contexts for p in ctx.source_refs.providers})
    expiries = [
        ctx.retention_expires_at
        for ctx in sub_contexts
        if ctx.retention_expires_at is not None
    ]
    ev_refs = [
        EvidenceReferenceRecord(
            reference_type="domain",
            reference_id=domain.registrable_domain,
            detail=f"observed_ads={domain.total_observed_ads}; shared domain never implies shared ownership",
        )
    ]
    for ctx in sub_contexts:
        ev_refs.extend(ctx.evidence_references)

    return ExtractedCampaignContext(
        origin="domain",
        source_refs=CampaignDraftSourceRef(
            origin="domain",
            registrable_domain=domain.registrable_domain,
            providers=tuple(providers),
            earliest_retention_expires_at=min(expiries) if expiries else None,
        ),
        creative_references=tuple(
            c for ctx in sub_contexts for c in ctx.creative_references
        )[:20],
        reference_ad_copy=tuple(
            c for ctx in sub_contexts for c in ctx.reference_ad_copy
        )[:10],
        evidence_references=tuple(ev_refs[:30]),
        suggested_country_code=next(
            (ctx.suggested_country_code for ctx in sub_contexts if ctx.suggested_country_code),
            None,
        ),
        suggested_creative_format=next(
            (
                ctx.suggested_creative_format
                for ctx in sub_contexts
                if ctx.suggested_creative_format is not None
            ),
            None,
        ),
        product_profile=None,
        reference_analytics=next(
            (
                ctx.reference_analytics
                for ctx in sub_contexts
                if ctx.reference_analytics is not None
                and ctx.reference_analytics.data_quality != "INSUFFICIENT_DATA"
            ),
            None,
        ),
        reference_evidence=next(
            (ctx.reference_evidence for ctx in sub_contexts if ctx.reference_evidence),
            (),
        ),
        retention_expires_at=min(expiries) if expiries else None,
        extra_limitations=(
            "Public verified domain references only; shared domains never prove shared Fanpage ownership or private ad settings.",
        ),
    )


def redact_plan_if_revoked(
    plan: CampaignPlan,
    *,
    policy_registry: SourcePolicyRegistry,
    benchmarks: BenchmarkRegistry,
    evaluated_at: datetime,
    db_ad_statuses: Mapping[UUID, AuthorizedSourceStatus] | None = None,
    db_winning_product_valid: bool | None = None,
) -> CampaignPlan:
    """Redact any disclosed advertisement copy, creative refs, and evidence if revoked or expired."""

    if plan.source_origin == "manual_product" and not plan.source_refs.providers:
        return plan

    now = evaluated_at.astimezone(UTC)
    reasons: list[str] = list(plan.source_redaction_reasons)
    permitted = policy_registry.storable_providers()

    for prov in plan.source_refs.providers:
        policy = policy_registry.get(prov)
        if prov not in permitted or policy.permission_status.casefold() in INVALID_PERMISSION_STATUSES:
            reasons.append("source_provider_revoked_or_denied")
        elif (
            plan.country_code is not None
            and policy.allowed_countries is not None
            and plan.country_code.upper() not in policy.allowed_countries
        ):
            reasons.append("source_country_out_of_scope")

    if (
        plan.source_refs.earliest_retention_expires_at is not None
        and plan.source_refs.earliest_retention_expires_at <= now
    ):
        reasons.append("source_retention_expired")

    if db_ad_statuses is not None and plan.source_refs.advertisement_ids:
        for ad_id in plan.source_refs.advertisement_ids:
            status = db_ad_statuses.get(ad_id)
            if (
                status is None
                or not status.authorized
                or (
                    status.earliest_retention_expires_at is not None
                    and status.earliest_retention_expires_at <= now
                )
            ):
                reasons.append("source_record_revoked_or_missing")
                break

    if plan.source_origin == "winning_product" and db_winning_product_valid is False:
        reasons.append("winning_product_evidence_revoked_or_expired")

    for copy_item in plan.reference_ad_copy:
        if copy_item.redacted:
            continue
        if (
            copy_item.provider not in permitted
            or copy_item.permission_status.casefold() in INVALID_PERMISSION_STATUSES
            or (copy_item.expires_at is not None and copy_item.expires_at <= now)
        ):
            reasons.append("reference_ad_copy_revoked_or_expired")
            break

    unique_reasons = tuple(dict.fromkeys(reasons))
    if not unique_reasons:
        return plan

    redacted_copies = tuple(
        ReferenceAdCopy(
            provider="redacted",
            library_id="redacted",
            page_id=None,
            page_name=None,
            title=None,
            body=None,
            description=None,
            cta_text=None,
            landing_url=None,
            observed_at=None,
            expires_at=None,
            permission_status="revoked_or_expired",
            redacted=True,
            redacted_reason=unique_reasons[0],
        )
        for _ in plan.reference_ad_copy
    )
    redacted_creatives = tuple(
        CreativeReference(
            provider="redacted",
            library_id=None,
            creative_id=None,
            media_type="unknown",
            media_url=None,
            thumbnail_url=None,
            sha256=None,
            perceptual_hash=None,
            creative_group_id=None,
            permission_reference=None,
            redacted=True,
            url_withheld_reason=unique_reasons[0],
        )
        for _ in plan.creative_references
    )
    kept_evidence = [
        ev
        for ev in plan.evidence_references
        if ev.reference_type in {"benchmark", "user_input"}
    ]
    kept_evidence.append(
        EvidenceReferenceRecord(
            reference_type="advertisement",
            reference_id="redacted",
            detail=f"Source reference withheld ({', '.join(unique_reasons)}).",
        )
    )

    updated_budget_plan = plan.budget_plan
    updated_template = plan.campaign_template
    if plan.budget_plan.has_verified_evidence:
        raw_manual = plan.created_from_plan_input.get("manual_assumptions")
        manual_assumptions = (
            ManualSimulationAssumptions.model_validate(raw_manual)
            if raw_manual is not None
            else None
        )
        rebuilt_req = BudgetPlanRequest(
            mode=plan.budget_mode,
            objective=plan.objective,
            target_metric=plan.target_metric,
            target_results=plan.target_results,
            total_budget=plan.total_budget_input,
            currency=plan.currency,
            measurement_context=plan.budget_plan.measurement_context,
            campaign_start_date=plan.start_date,
            campaign_end_date=plan.end_date,
            campaign_duration_days=plan.campaign_duration_days,
            manual_assumptions=manual_assumptions,
            assumption_strategy=plan.created_from_plan_input.get(
                "assumption_strategy", "fallback"
            ),
        )
        if plan.target_results is not None or plan.total_budget_input is not None:
            updated_budget_plan = calculate_budget_plan(
                rebuilt_req,
                benchmarks=benchmarks,
                evaluated_at=now,
                reference_analytics=None,
                reference_evidence=(),
            )
            alloc_raw = plan.created_from_plan_input.get("ad_group_allocations", ())
            alloc_overrides = tuple(
                AdGroupAllocationOverride.model_validate(item) for item in alloc_raw
            )
            updated_template = build_campaign_template(
                objective=plan.objective,
                publisher_platforms=plan.publisher_platforms,
                creative_format=plan.creative_format,
                target_audience=plan.target_audience,
                total_budget=updated_budget_plan.estimated_total_budget,
                campaign_duration_days=plan.campaign_duration_days,
                currency=plan.currency,
                allocation_overrides=alloc_overrides,
            )

    updated_limitations = tuple(
        dict.fromkeys(
            plan.data_limitations
            + (
                f"Referenced advertisement data was redacted because source permission or retention expired ({', '.join(unique_reasons)}).",
            )
        )
    )
    sanitized_refs = CampaignDraftSourceRef(
        origin=plan.source_refs.origin,
        advertisement_ids=(),
        creative_group_id=None,
        product_group_key=None,
        fanpage_identity=None,
        registrable_domain=None,
        providers=(),
        earliest_retention_expires_at=None,
    )
    return plan.model_copy(
        update={
            "source_refs": sanitized_refs,
            "product_profile": None if plan.source_origin == "winning_product" else plan.product_profile,
            "creative_references": redacted_creatives,
            "reference_ad_copy": redacted_copies,
            "evidence_references": tuple(kept_evidence),
            "budget_plan": updated_budget_plan,
            "total_budget": updated_budget_plan.estimated_total_budget,
            "daily_budget": updated_budget_plan.estimated_daily_budget,
            "campaign_template": updated_template,
            "ad_group_templates": updated_template.ad_group_templates,
            "data_limitations": updated_limitations,
            "source_redaction_applied": True,
            "source_redaction_reasons": unique_reasons,
        }
    )


def _infer_creative_format(
    media_types: Sequence[str],
) -> Literal["image", "video", "mixed"] | None:
    cleaned = {item for item in media_types if item in {"image", "video"}}
    if not cleaned:
        return None
    if cleaned == {"image"}:
        return "image"
    if cleaned == {"video"}:
        return "video"
    return "mixed"
