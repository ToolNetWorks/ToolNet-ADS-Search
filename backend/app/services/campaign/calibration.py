"""Weighted benchmark calibration from owned/authorized campaign performance data (TASK 13 V2)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.schemas.analytics import ScenarioValues
from backend.app.schemas.metrics import Currency, MetricAmount
from backend.app.services.campaign.currency import round_currency, round_rate
from backend.app.services.campaign.exceptions import CampaignBudgetError
from backend.app.services.campaign.schemas import (
    CAMPAIGN_PLAN_FORMULA_VERSION,
    BenchmarkIntelligenceClassification,
    CampaignObjective,
    ConfidenceLevel,
    ManualSimulationAssumptions,
)


class OwnedCampaignObservation(BaseModel):
    """Spend/delivery observation for an owned/authorized campaign or daily row."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    campaign_id: str | None = Field(default=None, max_length=120)
    campaign_name: str | None = Field(default=None, max_length=200)
    date_start: date
    date_end: date
    currency: Currency
    spend: MetricAmount = Field(ge=0)
    impressions: int = Field(ge=0, le=999_999_999_999_999_999, strict=True)
    reach: int | None = Field(default=None, ge=0, le=999_999_999_999_999_999, strict=True)
    clicks: int | None = Field(default=None, ge=0, le=999_999_999_999_999_999, strict=True)
    conversations: int | None = Field(default=None, ge=0, le=999_999_999_999_999_999, strict=True)
    scope_type: Literal["campaign_aggregate", "daily_rows"] = "campaign_aggregate"

    @model_validator(mode="after")
    def validate_observation(self) -> OwnedCampaignObservation:
        if self.date_end < self.date_start:
            raise ValueError("Observation date_end cannot precede date_start.")
        if self.reach is not None and self.impressions > 0 and self.reach > self.impressions:
            raise ValueError("Valid reach cannot exceed impressions (Frequency must be >= 1).")
        if self.clicks is not None and self.impressions >= 0 and self.clicks > self.impressions:
            raise ValueError("Clicks cannot exceed impressions (CTR cannot exceed 1).")
        if self.reach is not None and self.conversations is not None and self.reach > 0 and self.conversations > self.reach:
            raise ValueError("Conversations cannot exceed valid reach under Reach-based CVR definition.")
        return self


class BenchmarkCalibrationRequest(BaseModel):
    """Input payload for weighted calibration from owned campaign observations."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    currency: Currency
    observations: tuple[OwnedCampaignObservation, ...] = Field(min_length=1, max_length=200)
    reported_unique_reach: int | None = Field(
        default=None, ge=1, le=999_999_999_999_999_999, strict=True
    )
    reach_scope_consistent: bool = True
    country: str | None = Field(default=None, pattern=r"^(?:[A-Z]{2}|EU)$")
    industry: str | None = Field(default=None, min_length=1, max_length=120)
    publisher_platform: str | None = Field(default=None, min_length=1, max_length=64)
    objective: CampaignObjective | None = None
    ownership_confirmed: bool = Field(default=True, strict=True)

    @model_validator(mode="after")
    def validate_request(self) -> BenchmarkCalibrationRequest:
        if not self.ownership_confirmed:
            raise ValueError("Calibration requires confirmation that data belongs to owned or authorized campaigns.")
        currencies = {obs.currency for obs in self.observations}
        if currencies != {self.currency}:
            raise ValueError("All observations must use the same currency as calibration currency.")
        total_spend = sum((obs.spend for obs in self.observations), start=Decimal(0))
        if total_spend <= 0:
            raise ValueError("Total observed spend across calibration inputs must be strictly positive.")
        total_impressions = sum(obs.impressions for obs in self.observations)
        if self.reported_unique_reach is not None and total_impressions > 0 and self.reported_unique_reach > total_impressions:
            raise ValueError("reported_unique_reach cannot exceed total impressions (Frequency >= 1).")
        return self


class CalibratedMetricSummary(BaseModel):
    """Single calibrated weighted metric with explicit classification and availability state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_name: Literal[
        "cpm",
        "frequency",
        "ctr",
        "conversation_rate",
        "cpc",
        "cost_per_conversation",
    ]
    classification: BenchmarkIntelligenceClassification
    value: MetricAmount | None = None
    unit: str
    currency: Currency | None = None
    formula: str
    numerator: Decimal | None = None
    denominator: Decimal | None = None
    unavailable_reason: str | None = None


class BenchmarkCalibrationResult(BaseModel):
    """Weighted campaign benchmark calibration output with strict sample & Reach guards."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: Currency
    observation_count: int
    observation_days: int
    observation_start: date
    observation_end: date
    early_calibration_window: bool
    confidence_level: ConfidenceLevel
    formula_version: str = CAMPAIGN_PLAN_FORMULA_VERSION
    total_spend: MetricAmount
    total_impressions: int
    valid_unique_reach: int | None = None
    total_clicks: int | None = None
    total_conversations: int | None = None
    cpm: CalibratedMetricSummary
    frequency: CalibratedMetricSummary
    ctr: CalibratedMetricSummary
    conversation_rate: CalibratedMetricSummary
    cpc: CalibratedMetricSummary
    cost_per_conversation: CalibratedMetricSummary
    suggested_assumptions: ManualSimulationAssumptions | None = None
    warnings: tuple[str, ...] = ()
    methodology: tuple[str, ...] = ()
    cvr_definition: str = (
        "CVR = ΣConversations / Valid Unique Reach (tính trên Reach hợp lệ cùng phạm vi thời gian & đối tượng)."
    )


def calibrate_benchmarks_from_observations(
    request: BenchmarkCalibrationRequest,
) -> BenchmarkCalibrationResult:
    """Calibrate benchmarks from owned campaign observations using spend/impression-weighted sums."""

    obs_list = request.observations
    if not obs_list:
        raise CampaignBudgetError()

    min_date = min(item.date_start for item in obs_list)
    max_date = max(item.date_end for item in obs_list)
    observation_days = (max_date - min_date).days + 1
    early_window = 3 <= observation_days <= 7

    warnings: list[str] = []
    methodology: list[str] = [
        "CPM = ΣSpend / ΣImpressions × 1000 (có trọng số theo quy mô, không lấy trung bình cộng đơn giản).",
        "CTR = ΣClicks / ΣImpressions; CPC = ΣSpend / ΣClicks; Cost Per Conversation = ΣSpend / ΣConversations.",
    ]

    with localcontext() as ctx:
        ctx.prec = 60
        total_spend_raw = sum((item.spend for item in obs_list), start=Decimal(0))
        total_impressions = sum(item.impressions for item in obs_list)
        total_spend = round_currency(total_spend_raw, request.currency)

        if total_impressions > 0:
            cpm_raw = (total_spend_raw / Decimal(total_impressions)) * Decimal(1000)
            cpm_metric = CalibratedMetricSummary(
                metric_name="cpm",
                classification="OBSERVED",
                value=round_currency(cpm_raw, request.currency),
                unit="currency_per_1000_impressions",
                currency=request.currency,
                formula="ΣSpend / ΣImpressions × 1000",
                numerator=total_spend,
                denominator=Decimal(total_impressions),
            )
        else:
            cpm_metric = CalibratedMetricSummary(
                metric_name="cpm",
                classification="UNAVAILABLE",
                unit="currency_per_1000_impressions",
                currency=request.currency,
                formula="ΣSpend / ΣImpressions × 1000",
                unavailable_reason="zero_impressions",
            )
            warnings.append("Tổng Impressions bằng 0 nên không thể tính CPM có trọng số.")

        # Click-weighted metrics across rows reporting clicks
        click_rows = [item for item in obs_list if item.clicks is not None]
        if click_rows:
            click_spend_raw = sum((item.spend for item in click_rows), start=Decimal(0))
            click_impr = sum(item.impressions for item in click_rows)
            total_clicks = sum(int(item.clicks or 0) for item in click_rows)
        else:
            click_spend_raw = Decimal(0)
            click_impr = 0
            total_clicks = None

        if total_clicks is not None and click_impr > 0 and total_clicks > 0:
            ctr_raw = Decimal(total_clicks) / Decimal(click_impr)
            if ctr_raw <= Decimal(1):
                ctr_metric = CalibratedMetricSummary(
                    metric_name="ctr",
                    classification="OBSERVED",
                    value=round_rate(ctr_raw),
                    unit="fraction",
                    formula="ΣClicks / ΣImpressions",
                    numerator=Decimal(total_clicks),
                    denominator=Decimal(click_impr),
                )
            else:
                ctr_metric = CalibratedMetricSummary(
                    metric_name="ctr",
                    classification="UNAVAILABLE",
                    unit="fraction",
                    formula="ΣClicks / ΣImpressions",
                    unavailable_reason="ctr_exceeds_1",
                )
            cpc_raw = click_spend_raw / Decimal(total_clicks)
            cpc_metric = CalibratedMetricSummary(
                metric_name="cpc",
                classification="OBSERVED",
                value=round_currency(cpc_raw, request.currency),
                unit="currency_per_click",
                currency=request.currency,
                formula="ΣSpend / ΣClicks",
                numerator=round_currency(click_spend_raw, request.currency),
                denominator=Decimal(total_clicks),
            )
        else:
            reason = "missing_clicks_data" if total_clicks is None else "zero_clicks_or_impressions"
            ctr_metric = CalibratedMetricSummary(
                metric_name="ctr",
                classification="UNAVAILABLE",
                unit="fraction",
                formula="ΣClicks / ΣImpressions",
                unavailable_reason=reason,
            )
            cpc_metric = CalibratedMetricSummary(
                metric_name="cpc",
                classification="UNAVAILABLE",
                unit="currency_per_click",
                currency=request.currency,
                formula="ΣSpend / ΣClicks",
                unavailable_reason=reason,
            )

        # Conversation-weighted cost across rows reporting conversations
        conv_rows = [item for item in obs_list if item.conversations is not None]
        if conv_rows:
            conv_spend_raw = sum((item.spend for item in conv_rows), start=Decimal(0))
            total_conversations = sum(int(item.conversations or 0) for item in conv_rows)
        else:
            conv_spend_raw = Decimal(0)
            total_conversations = None

        if total_conversations is not None and total_conversations > 0:
            cpconv_raw = conv_spend_raw / Decimal(total_conversations)
            cpconv_metric = CalibratedMetricSummary(
                metric_name="cost_per_conversation",
                classification="OBSERVED",
                value=round_currency(cpconv_raw, request.currency),
                unit="currency_per_conversation",
                currency=request.currency,
                formula="ΣSpend / ΣConversations",
                numerator=round_currency(conv_spend_raw, request.currency),
                denominator=Decimal(total_conversations),
            )
        else:
            cpconv_metric = CalibratedMetricSummary(
                metric_name="cost_per_conversation",
                classification="UNAVAILABLE",
                unit="currency_per_conversation",
                currency=request.currency,
                formula="ΣSpend / ΣConversations",
                unavailable_reason="missing_or_zero_conversations",
            )

        # Strict Valid-Reach resolution: NEVER sum daily reach or distinct multi-campaign reaches
        has_daily_rows = any(item.scope_type == "daily_rows" for item in obs_list)
        valid_reach: int | None = None
        reach_unavailable_reason: str | None = None

        if not request.reach_scope_consistent:
            reach_unavailable_reason = "inconsistent_reach_scope_or_audience"
            warnings.append(
                "Phạm vi thời gian hoặc đối tượng của Reach không đồng nhất; Frequency và CVR không được tính để tránh sai lệch."
            )
        elif request.reported_unique_reach is not None:
            valid_reach = request.reported_unique_reach
        elif len(obs_list) == 1 and obs_list[0].scope_type == "campaign_aggregate" and obs_list[0].reach:
            valid_reach = obs_list[0].reach
        elif has_daily_rows:
            reach_unavailable_reason = "daily_reach_cannot_be_summed"
            warnings.append(
                "Không cộng Reach từng ngày để suy ra tổng Reach duy nhất của toàn chiến dịch. Vui lòng cung cấp Reach khử trùng (reported_unique_reach) cho toàn khoảng thời gian."
            )
        elif len(obs_list) > 1:
            reach_unavailable_reason = "multi_campaign_reach_cannot_be_summed"
            warnings.append(
                "Không cộng gộp Reach của nhiều chiến dịch/tập quảng cáo khác nhau vì có trùng lặp người xem. Cần nhập Reach khử trùng toàn tài khoản/nhóm chiến dịch."
            )
        else:
            reach_unavailable_reason = "missing_valid_unique_reach"

        if valid_reach is not None and valid_reach > 0 and total_impressions >= valid_reach:
            freq_raw = Decimal(total_impressions) / Decimal(valid_reach)
            freq_metric = CalibratedMetricSummary(
                metric_name="frequency",
                classification="OBSERVED",
                value=round_rate(freq_raw),
                unit="ratio",
                formula="ΣImpressions / Valid Unique Reach",
                numerator=Decimal(total_impressions),
                denominator=Decimal(valid_reach),
            )
            methodology.append(
                "Frequency = ΣImpressions / Reach khử trùng hợp lệ trong cùng phạm vi thời gian và đối tượng."
            )
        else:
            freq_reason = reach_unavailable_reason or (
                "incompatible_frequency_lt_1"
                if valid_reach is not None and total_impressions < valid_reach
                else "missing_valid_unique_reach"
            )
            freq_metric = CalibratedMetricSummary(
                metric_name="frequency",
                classification="UNAVAILABLE",
                unit="ratio",
                formula="ΣImpressions / Valid Unique Reach",
                unavailable_reason=freq_reason,
            )

        all_rows_report_conv = len(conv_rows) == len(obs_list)
        if (
            valid_reach is not None
            and valid_reach > 0
            and total_conversations is not None
            and total_conversations > 0
            and all_rows_report_conv
        ):
            cvr_raw = Decimal(total_conversations) / Decimal(valid_reach)
            if cvr_raw <= Decimal(1):
                cvr_metric = CalibratedMetricSummary(
                    metric_name="conversation_rate",
                    classification="OBSERVED",
                    value=round_rate(cvr_raw),
                    unit="fraction",
                    formula="ΣConversations / Valid Unique Reach",
                    numerator=Decimal(total_conversations),
                    denominator=Decimal(valid_reach),
                )
            else:
                cvr_metric = CalibratedMetricSummary(
                    metric_name="conversation_rate",
                    classification="UNAVAILABLE",
                    unit="fraction",
                    formula="ΣConversations / Valid Unique Reach",
                    unavailable_reason="cvr_exceeds_1",
                )
                warnings.append(
                    "Số hội thoại vượt quá Reach khử trùng nên không áp dụng làm CVR hợp lệ trên Reach."
                )
        else:
            cvr_reason = (
                "partial_conversation_coverage_for_reach_window"
                if not all_rows_report_conv and conv_rows
                else (reach_unavailable_reason or cpconv_metric.unavailable_reason or "missing_valid_unique_reach")
            )
            cvr_metric = CalibratedMetricSummary(
                metric_name="conversation_rate",
                classification="UNAVAILABLE",
                unit="fraction",
                formula="ΣConversations / Valid Unique Reach",
                unavailable_reason=cvr_reason,
            )

    if observation_days < 3:
        warnings.append(
            f"Mẫu dữ liệu rất ngắn ({observation_days} ngày < 3 ngày): độ nhiễu cao, chỉ nên tham khảo tạm thời và tiếp tục thu thập."
        )
        confidence: ConfidenceLevel = "low"
    elif early_window:
        warnings.append(
            f"Hiệu chỉnh sớm theo {observation_days} ngày đầu chiến dịch (3–7 ngày): mẫu dữ liệu ngắn có thể biến động do giai đoạn máy học (learning phase) chưa ổn định."
        )
        confidence = "medium" if total_impressions >= 25_000 and (total_conversations or 0) >= 20 else "low"
    elif total_impressions >= 50_000 and cpm_metric.value is not None:
        confidence = "high"
    elif total_impressions >= 10_000:
        confidence = "medium"
    else:
        confidence = "low"
        warnings.append(
            f"Tổng lượt hiển thị quan sát còn thấp ({total_impressions:,}): độ tin cậy ở mức thấp."
        )

    assumptions_dict: dict[str, object] = {"currency": request.currency}
    for key, metric_obj in (
        ("cpm", cpm_metric),
        ("frequency", freq_metric),
        ("ctr", ctr_metric),
        ("conversation_rate", cvr_metric),
        ("cpc", cpc_metric),
        ("cost_per_conversation", cpconv_metric),
    ):
        if metric_obj.value is not None:
            assumptions_dict[key] = ScenarioValues(
                low=metric_obj.value,
                base=metric_obj.value,
                high=metric_obj.value,
            )
    assumptions_dict["note"] = (
        f"Calibrated weighted metrics ({observation_days}d window, {min_date.isoformat()}..{max_date.isoformat()}, impressions={total_impressions})."
    )
    suggested_assumptions = ManualSimulationAssumptions.model_validate(assumptions_dict)

    return BenchmarkCalibrationResult(
        currency=request.currency,
        observation_count=len(obs_list),
        observation_days=observation_days,
        observation_start=min_date,
        observation_end=max_date,
        early_calibration_window=early_window,
        confidence_level=confidence,
        total_spend=total_spend,
        total_impressions=total_impressions,
        valid_unique_reach=valid_reach,
        total_clicks=total_clicks,
        total_conversations=total_conversations,
        cpm=cpm_metric,
        frequency=freq_metric,
        ctr=ctr_metric,
        conversation_rate=cvr_metric,
        cpc=cpc_metric,
        cost_per_conversation=cpconv_metric,
        suggested_assumptions=suggested_assumptions,
        warnings=tuple(dict.fromkeys(warnings)),
        methodology=tuple(methodology),
    )
