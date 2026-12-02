"""JSON and CSV export contracts for CampaignPlan and CampaignDraft (TASK 13)."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from typing import Any

from backend.app.schemas.analytics import AnalyticsMetric
from backend.app.services.campaign.schemas import (
    CAMPAIGN_DRAFT_CONTRACT_VERSION,
    CampaignDraft,
    CampaignExportResult,
    CampaignPlan,
)

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_csv_cell(value: object) -> str:
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in _CSV_FORMULA_PREFIXES:
        return "'" + text
    return text


def build_export_payload(
    plan: CampaignPlan,
    *,
    draft: CampaignDraft | None = None,
    exported_at: datetime,
) -> dict[str, Any]:
    """Assemble the complete versioned export dictionary for JSON serialization."""

    bp = plan.budget_plan
    ad_analytics = bp.analytics
    payload: dict[str, Any] = {
        "contract_version": CAMPAIGN_DRAFT_CONTRACT_VERSION,
        "exported_at": exported_at.astimezone(UTC).isoformat(),
        "draft_metadata": (
            {
                "draft_id": str(draft.draft_id),
                "tenant_id": str(draft.tenant_id),
                "owner_user_id": str(draft.owner_user_id),
                "version": draft.version,
                "status": draft.status,
                "copied_from_draft_id": (
                    str(draft.copied_from_draft_id)
                    if draft.copied_from_draft_id is not None
                    else None
                ),
                "created_at": draft.created_at.isoformat(),
                "updated_at": draft.updated_at.isoformat(),
            }
            if draft is not None
            else None
        ),
        "input_parameters": {
            "plan_name": plan.plan_name,
            "objective": plan.objective,
            "country_code": plan.country_code,
            "geographic_scope": plan.geographic_scope,
            "platform": plan.platform,
            "publisher_platforms": list(plan.publisher_platforms),
            "currency": plan.currency,
            "creative_format": plan.creative_format,
            "start_date": plan.start_date.isoformat() if plan.start_date else None,
            "end_date": plan.end_date.isoformat() if plan.end_date else None,
            "campaign_duration_days": plan.campaign_duration_days,
            "budget_mode": plan.budget_mode,
            "target_metric": plan.target_metric,
            "target_results": plan.target_results,
            "total_budget_input": (
                str(plan.total_budget_input)
                if plan.total_budget_input is not None
                else None
            ),
            "daily_budget_input": (
                str(plan.daily_budget_input)
                if plan.daily_budget_input is not None
                else None
            ),
            "budget_input_type": plan.budget_input_type,
            "measurement_context": bp.measurement_context.model_dump(mode="json"),
            "target_audience": plan.target_audience.model_dump(mode="json"),
            "source_origin": plan.source_origin,
            "product_input": (
                plan.product_input.model_dump(mode="json")
                if plan.product_input is not None
                else None
            ),
            "editable_copy": plan.editable_copy.model_dump(mode="json"),
        },
        "calculation_result": {
            "total_budget": _metric_dict(plan.total_budget),
            "daily_budget": _metric_dict(plan.daily_budget),
            "expected_results": _metric_dict(bp.expected_results),
            "cpm": _metric_dict(ad_analytics.cost_metrics.estimated_cpm),
            "cost_per_reach": _metric_dict(
                ad_analytics.cost_metrics.estimated_cost_per_reach
            ),
            "cost_per_1000_reach": _metric_dict(
                ad_analytics.cost_metrics.estimated_cost_per_1000_reach
            ),
            "cpc": _metric_dict(ad_analytics.cost_metrics.estimated_cpc),
            "cost_per_conversation": _metric_dict(
                ad_analytics.cost_metrics.estimated_cost_per_conversation
            ),
            "impressions": _metric_dict(
                ad_analytics.estimated_metrics.estimated_impressions
            ),
            "reach": _metric_dict(ad_analytics.estimated_metrics.estimated_reach),
            "frequency": _metric_dict(
                ad_analytics.estimated_metrics.estimated_frequency
            ),
            "ctr": _metric_dict(ad_analytics.performance_metrics.estimated_ctr),
            "clicks": _metric_dict(ad_analytics.performance_metrics.estimated_clicks),
            "conversation_rate": _metric_dict(
                ad_analytics.performance_metrics.estimated_conversation_rate
            ),
            "conversations": _metric_dict(
                ad_analytics.performance_metrics.estimated_conversations
            ),
            "plan_status": plan.plan_status,
            "missing_fields": list(plan.missing_fields),
            "cvr_definition": plan.cvr_definition,
            "confidence_level": bp.confidence_level,
            "daily_budget_disclaimer": bp.daily_budget_disclaimer,
        },
        "scenario_breakdown": (
            plan.scenario_breakdown.model_dump(mode="json")
            if plan.scenario_breakdown is not None
            else None
        ),
        "benchmark_snapshot": [
            item.model_dump(mode="json") for item in plan.benchmark_snapshot
        ],
        "scenarios": {
            "total_budget": _scenario_dict(plan.total_budget),
            "daily_budget": _scenario_dict(plan.daily_budget),
            "expected_results": _scenario_dict(bp.expected_results),
            "impressions": _scenario_dict(
                ad_analytics.estimated_metrics.estimated_impressions
            ),
            "reach": _scenario_dict(ad_analytics.estimated_metrics.estimated_reach),
            "clicks": _scenario_dict(
                ad_analytics.performance_metrics.estimated_clicks
            ),
            "conversations": _scenario_dict(
                ad_analytics.performance_metrics.estimated_conversations
            ),
            "ad_group_allocations": [
                {
                    "group_key": g.group_key,
                    "name": g.name,
                    "allocation_percent": str(g.allocation_percent),
                    "total_budget": _scenario_dict(g.allocated_total_budget),
                    "daily_budget": _scenario_dict(g.allocated_daily_budget),
                }
                for g in plan.ad_group_templates
            ],
        },
        "campaign_template": plan.campaign_template.model_dump(mode="json"),
        "creative_references": [
            item.model_dump(mode="json") for item in plan.creative_references
        ],
        "reference_ad_copy": [
            item.model_dump(mode="json") for item in plan.reference_ad_copy
        ],
        "evidence_references": [
            item.model_dump(mode="json") for item in plan.evidence_references
        ],
        "parameter_provenance": [
            item.model_dump(mode="json") for item in bp.parameter_provenance
        ],
        "formula_version": plan.formula_version,
        "template_version": plan.template_version,
        "analytics_version": bp.analytics_version,
        "benchmark_version": list(plan.benchmark_version),
        "benchmark_fingerprint": bp.benchmark_fingerprint,
        "assumptions": list(plan.assumptions),
        "data_limitations": list(plan.data_limitations),
        "source_redaction_applied": plan.source_redaction_applied,
        "source_redaction_reasons": list(plan.source_redaction_reasons),
        "competitor_private_data_claimed": plan.competitor_private_data_claimed,
        "auto_launch_enabled": plan.auto_launch_enabled,
        "disclaimer": plan.disclaimer,
    }
    return payload


def export_campaign_json(
    plan: CampaignPlan,
    *,
    draft: CampaignDraft | None = None,
    exported_at: datetime,
) -> CampaignExportResult:
    """Export CampaignPlan / CampaignDraft as structured JSON."""

    payload = build_export_payload(plan, draft=draft, exported_at=exported_at)
    slug = (
        str(draft.draft_id)
        if draft is not None
        else f"{plan.objective}-{plan.source_origin}"
    )
    return CampaignExportResult(
        export_format="json",
        filename=f"campaign-plan-{slug}.json",
        content_type="application/json",
        content=json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        payload=payload,
        source_redaction_applied=plan.source_redaction_applied,
        source_redaction_reasons=plan.source_redaction_reasons,
    )


def export_campaign_csv(
    plan: CampaignPlan,
    *,
    draft: CampaignDraft | None = None,
    exported_at: datetime,
) -> CampaignExportResult:
    """Export CampaignPlan / CampaignDraft as formula-safe UTF-8 CSV."""

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "section",
            "key",
            "label",
            "low",
            "base",
            "high",
            "unit",
            "currency",
            "status",
            "classification",
            "source_kind",
            "reference",
            "notes",
        ]
    )

    def write_row(
        section: str,
        key: str,
        label: str,
        *,
        low: object = "",
        base: object = "",
        high: object = "",
        unit: object = "",
        currency: object = "",
        status: object = "",
        classification: object = "",
        source_kind: object = "",
        reference: object = "",
        notes: object = "",
    ) -> None:
        writer.writerow(
            [
                _safe_csv_cell(section),
                _safe_csv_cell(key),
                _safe_csv_cell(label),
                _safe_csv_cell(low),
                _safe_csv_cell(base),
                _safe_csv_cell(high),
                _safe_csv_cell(unit),
                _safe_csv_cell(currency),
                _safe_csv_cell(status),
                _safe_csv_cell(classification),
                _safe_csv_cell(source_kind),
                _safe_csv_cell(reference),
                _safe_csv_cell(notes),
            ]
        )

    bp = plan.budget_plan
    if draft is not None:
        write_row("draft", "draft_id", "Draft ID", base=draft.draft_id)
        write_row("draft", "tenant_id", "Tenant ID", base=draft.tenant_id)
        write_row("draft", "owner_user_id", "Owner User ID", base=draft.owner_user_id)
        write_row("draft", "version", "Draft Version", base=draft.version)
        write_row("draft", "status", "Draft Status", base=draft.status)

    write_row("input_parameters", "plan_name", "Campaign Name", base=plan.plan_name)
    write_row("input_parameters", "objective", "Objective", base=plan.objective)
    write_row(
        "input_parameters",
        "geographic_scope",
        "Geographic Scope",
        base=plan.geographic_scope,
    )
    write_row("input_parameters", "platform", "Platform", base=plan.platform)
    write_row("input_parameters", "currency", "Currency", base=plan.currency)
    write_row(
        "input_parameters",
        "creative_format",
        "Creative Format",
        base=plan.creative_format,
    )
    write_row(
        "input_parameters",
        "campaign_duration_days",
        "Campaign Duration Days",
        base=plan.campaign_duration_days,
        unit="days",
    )
    write_row("input_parameters", "budget_mode", "Budget Mode", base=plan.budget_mode)
    write_row(
        "input_parameters", "target_metric", "Target Metric", base=plan.target_metric
    )
    write_row(
        "input_parameters",
        "target_results",
        "Target Results",
        base=plan.target_results,
    )
    write_row(
        "input_parameters",
        "total_budget_input",
        "Total Budget Input",
        base=plan.total_budget_input,
        currency=plan.currency if plan.total_budget_input is not None else "",
    )
    write_row(
        "input_parameters",
        "source_origin",
        "Source Origin",
        base=plan.source_origin,
    )

    prov_by_name = {
        p.parameter_name: p.source_kind for p in bp.parameter_provenance
    }
    ad_analytics = bp.analytics
    metric_rows: tuple[tuple[str, str, AnalyticsMetric, str], ...] = (
        ("total_budget", "Projected Total Budget", plan.total_budget, ""),
        ("daily_budget", "Average Daily Budget", plan.daily_budget, bp.daily_budget_disclaimer),
        ("expected_results", f"Expected {plan.target_metric}", bp.expected_results, ""),
        ("impressions", "Estimated Impressions", ad_analytics.estimated_metrics.estimated_impressions, ""),
        ("reach", "Estimated Reach", ad_analytics.estimated_metrics.estimated_reach, ""),
        ("frequency", "Frequency", ad_analytics.estimated_metrics.estimated_frequency, prov_by_name.get("frequency", "")),
        ("cpm", "CPM", ad_analytics.cost_metrics.estimated_cpm, prov_by_name.get("cpm", "")),
        ("cost_per_reach", "Cost per Reach", ad_analytics.cost_metrics.estimated_cost_per_reach, prov_by_name.get("cost_per_reach", "")),
        ("cost_per_1000_reach", "Cost per 1,000 Reach", ad_analytics.cost_metrics.estimated_cost_per_1000_reach, ""),
        ("ctr", "CTR", ad_analytics.performance_metrics.estimated_ctr, prov_by_name.get("ctr", "")),
        ("clicks", "Estimated Clicks", ad_analytics.performance_metrics.estimated_clicks, ""),
        ("cpc", "CPC", ad_analytics.cost_metrics.estimated_cpc, prov_by_name.get("cpc", "")),
        ("conversation_rate", "Conversation Rate", ad_analytics.performance_metrics.estimated_conversation_rate, prov_by_name.get("conversation_rate", "")),
        ("conversations", "Estimated Conversations", ad_analytics.performance_metrics.estimated_conversations, ""),
        ("cost_per_conversation", "Cost per Conversation", ad_analytics.cost_metrics.estimated_cost_per_conversation, prov_by_name.get("cost_per_conversation", "")),
    )
    for key, label, metric, extra in metric_rows:
        sc = metric.scenarios
        write_row(
            "calculation_result",
            key,
            label,
            low=sc.low if sc else "",
            base=sc.base if sc else "",
            high=sc.high if sc else "",
            unit=metric.unit,
            currency=metric.currency or "",
            status=metric.status,
            classification=metric.classification or "",
            source_kind=extra if extra in {"VERIFIED_EVIDENCE", "VERIFIED_BENCHMARK", "USER_ASSUMPTION", "UNAVAILABLE"} else "",
            reference=";".join(metric.evidence_references),
            notes=";".join(metric.reason_codes) if metric.reason_codes else (extra if extra == bp.daily_budget_disclaimer else ""),
        )

    for grp in plan.ad_group_templates:
        sc = grp.allocated_total_budget.scenarios
        write_row(
            "ad_group_allocation",
            grp.group_key,
            grp.name,
            low=sc.low if sc else "",
            base=sc.base if sc else "",
            high=sc.high if sc else "",
            unit="currency",
            currency=grp.allocated_total_budget.currency or "",
            status=grp.allocated_total_budget.status,
            classification=grp.allocated_total_budget.classification or "",
            notes=f"allocation_percent={grp.allocation_percent}%; optimization_goal={grp.optimization_goal}",
        )

    write_row(
        "versions",
        "formula_version",
        "Formula Version",
        base=plan.formula_version,
    )
    write_row(
        "versions",
        "template_version",
        "Template Version",
        base=plan.template_version,
    )
    write_row(
        "versions",
        "benchmark_version",
        "Benchmark Versions",
        base=";".join(plan.benchmark_version),
        notes=f"fingerprint={bp.benchmark_fingerprint}",
    )
    for idx, ev in enumerate(plan.evidence_references):
        write_row(
            "evidence_references",
            f"evidence_{idx + 1}",
            ev.reference_type,
            reference=ev.reference_id,
            notes=ev.detail or "",
        )
    for idx, assumption in enumerate(plan.assumptions):
        write_row("assumptions", f"assumption_{idx + 1}", "Assumption", notes=assumption)
    for idx, limitation in enumerate(plan.data_limitations):
        write_row(
            "data_limitations",
            f"limitation_{idx + 1}",
            "Limitation",
            notes=limitation,
        )
    if plan.source_redaction_applied:
        write_row(
            "redaction",
            "source_redaction_applied",
            "Source Redaction Applied",
            base="true",
            notes=";".join(plan.source_redaction_reasons),
        )
    write_row("disclaimer", "disclaimer", "Disclaimer", notes=plan.disclaimer)

    slug = (
        str(draft.draft_id)
        if draft is not None
        else f"{plan.objective}-{plan.source_origin}"
    )
    return CampaignExportResult(
        export_format="csv",
        filename=f"campaign-plan-{slug}.csv",
        content_type="text/csv; charset=utf-8",
        content=buf.getvalue(),
        payload=None,
        source_redaction_applied=plan.source_redaction_applied,
        source_redaction_reasons=plan.source_redaction_reasons,
    )


def _metric_dict(metric: AnalyticsMetric) -> dict[str, Any]:
    return metric.model_dump(mode="json")


def _scenario_dict(metric: AnalyticsMetric) -> dict[str, str] | None:
    if metric.scenarios is None:
        return None
    return {
        "low": str(metric.scenarios.low),
        "base": str(metric.scenarios.base),
        "high": str(metric.scenarios.high),
    }
