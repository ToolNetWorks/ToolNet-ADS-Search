"""Derive strict MetricComparisonContext & runtime metadata for stored ads without DB or API I/O."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

from backend.app.schemas.metrics import MetricComparisonContext, MetricScope
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.analytics.estimation.schemas import MONETARY_BENCHMARK_KINDS
from backend.app.utils.running_duration import compute_verified_running_days

_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_PLATFORM_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

_MESSAGE_CTA_CUES = (
    "send message",
    "message",
    "messenger",
    "whatsapp",
    "gui tin nhan",
    "nhan tin",
    "chat ngay",
    "tu van",
    "inbox",
)
_CALL_CTA_CUES = ("call now", "call", "goi ngay", "lien he dien thoai")
_LEAD_CTA_CUES = ("sign up", "dang ky", "apply now", "get quote", "nhan bao gia", "subscribe")
_TRAFFIC_CTA_CUES = (
    "shop now",
    "mua ngay",
    "order now",
    "dat hang",
    "learn more",
    "tim hieu them",
    "view shop",
    "book now",
    "watch more",
    "xem them",
)

# Transparent domain cue sets used ONLY to match against active verified benchmark
# industries already present in the exact same country + platform scope.
_INDUSTRY_CUE_GROUPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("f&b", "thit", "dac san", "am thuc", "thuc pham", "food", "beverage", "do an", "an uong"),
        (
            "thit",
            "gac bep",
            "dac san",
            "an vat",
            "mon ngon",
            "tay bac",
            "com nuong",
            "chay canh",
            "pho mai",
            "ngu coc",
            "thuc pham",
            "do an",
            "banh",
            "tra sua",
            "ca phe",
            "hai san",
            "nem",
            "gio cha",
            "lap xuong",
            "xuc xich",
            "hat dieu",
            "trai cay",
            "nong san",
            "am thuc",
        ),
    ),
    (
        ("thoi trang", "fashion", "apparel", "quan ao", "giay dep"),
        ("thoi trang", "quan ao", "ao khoac", "vay", "giay", "dep", "tui xach", "phu kien"),
    ),
    (
        ("my pham", "lam dep", "beauty", "cosmetic", "spa", "skincare"),
        ("my pham", "skincare", "serum", "kem chong nang", "spa", "tham my", "lam dep"),
    ),
    (
        ("gia dung", "noi that", "home", "furniture"),
        ("gia dung", "noi that", "sofa", "giuong", "nha bep"),
    ),
    (
        ("giao duc", "education", "khoa hoc"),
        ("khoa hoc", "tieng anh", "ielts", "dao tao", "luyen thi", "hoc vien"),
    ),
    (
        ("bat dong san", "real estate"),
        ("bat dong san", "can ho", "chung cu", "dat nen", "biet thu", "nha pho"),
    ),
)


@dataclass(frozen=True)
class ResolvedAdAnalyticsContext:
    """Resolved comparison context and runtime metadata for Analytics Engine V3."""

    context: MetricComparisonContext
    running_days: int | None
    observed_ads_in_group: int
    publisher_platform: str | None
    industry_inferred: bool
    objective_inferred: bool
    currency_inferred: bool


def _fold_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.replace("đ", "d").replace("Đ", "D"))
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_only.lower()).strip()


def _normalize_media_type(
    media_type: str | None,
    creative_media_types: Sequence[str] = (),
) -> Literal["image", "video", "mixed"] | None:
    if media_type in {"image", "video", "mixed"}:
        return media_type  # type: ignore[return-value]
    normalized = {item.strip().lower() for item in creative_media_types if item}
    has_image = bool(normalized & {"image", "photo", "carousel"})
    has_video = "video" in normalized
    if has_image and has_video:
        return "mixed"
    if has_video:
        return "video"
    if has_image:
        return "image"
    return None


def _resolve_geographic_scope(
    country_code: str | None,
    *,
    has_eu_reach: bool,
) -> str | None:
    if country_code:
        code = country_code.strip().upper()
        if _COUNTRY_RE.fullmatch(code):
            return f"country:{code}"
    if has_eu_reach:
        return "region:EU"
    return None


def infer_ad_objective(
    *,
    explicit_objective: str | None = None,
    cta: str | None = None,
    messaging_destinations: Sequence[str] = (),
) -> tuple[str | None, bool]:
    if explicit_objective and explicit_objective.strip():
        return explicit_objective.strip().lower()[:120], False
    if messaging_destinations:
        return "messages", True
    if not cta or not cta.strip():
        return None, False
    folded = _fold_text(cta)
    if any(cue in folded for cue in _MESSAGE_CTA_CUES):
        return "messages", True
    if any(cue in folded for cue in _CALL_CTA_CUES):
        return "calls", True
    if any(cue in folded for cue in _LEAD_CTA_CUES):
        return "leads", True
    if any(cue in folded for cue in _TRAFFIC_CTA_CUES):
        return "traffic", True
    return None, False


def infer_industry_from_benchmarks(
    *,
    explicit_industry: str | None,
    text_signals: Sequence[str],
    geographic_scope: str,
    platform: str,
    benchmarks: BenchmarkRegistry,
    evaluated_at: datetime,
) -> tuple[str | None, bool]:
    if explicit_industry and explicit_industry.strip():
        return explicit_industry.strip()[:120], False
    candidate_industries = sorted(
        {
            item.industry
            for item in benchmarks.benchmarks
            if item.verified
            and item.industry
            and item.geographic_scope == geographic_scope
            and item.platform == platform
            and item.valid_from <= evaluated_at < item.valid_until
        }
    )
    if not candidate_industries:
        return None, False
    combined = _fold_text(" ".join(part for part in text_signals if part))
    if not combined:
        return None, False

    best_industry: str | None = None
    best_score = 0
    for candidate in candidate_industries:
        folded_candidate = _fold_text(candidate)
        score = 0
        for label in re.split(r"[/|,]", folded_candidate):
            if label.strip() and f" {label.strip()} " in f" {combined} ":
                score += 2
        for industry_triggers, ad_cues in _INDUSTRY_CUE_GROUPS:
            if not any(trigger in folded_candidate for trigger in industry_triggers):
                continue
            score += sum(1 for cue in ad_cues if f" {cue} " in f" {combined} ")
            if score and folded_candidate in industry_triggers:
                score += 1
        if score == best_score and score > 0:
            best_industry = None
        if score > best_score:
            best_score = score
            best_industry = candidate
    if best_industry is None or best_score <= 0:
        return None, False
    return best_industry, True


def resolve_currency_for_scope(
    *,
    explicit_currency: str | None,
    geographic_scope: str,
    platform: str,
    benchmarks: BenchmarkRegistry,
    evaluated_at: datetime,
) -> tuple[str | None, bool]:
    if explicit_currency:
        normalized = explicit_currency.strip().upper()
        if _CURRENCY_RE.fullmatch(normalized):
            return normalized, False
    currencies = sorted(
        {
            item.currency
            for item in benchmarks.benchmarks
            if item.verified
            and item.kind in MONETARY_BENCHMARK_KINDS
            and item.currency is not None
            and item.geographic_scope == geographic_scope
            and item.platform == platform
            and item.valid_from <= evaluated_at < item.valid_until
        }
    )
    if len(currencies) == 1:
        return currencies[0], True
    return None, False


def compute_running_days(
    *,
    status: str,
    start_date: date | None,
    end_date: date | None,
    evaluated_at: datetime,
    status_observed_at: datetime | None,
    status_freshness_seconds: int = 86_400,
) -> int | None:
    """Use the shared status-aware UTC calendar duration policy."""

    return compute_verified_running_days(
        status=status,
        start_date=start_date,
        end_date=end_date,
        as_of=evaluated_at,
        status_observed_at=status_observed_at,
        status_freshness_seconds=status_freshness_seconds,
    )


def build_ad_analytics_context(
    *,
    source_provider: str,
    platform: str,
    country_code: str | None,
    benchmarks: BenchmarkRegistry,
    evaluated_at: datetime,
    start_date: date | None = None,
    end_date: date | None = None,
    status: str = "unknown",
    status_observed_at: datetime | None = None,
    status_freshness_seconds: int = 86_400,
    media_type: str | None = None,
    creative_media_types: Sequence[str] = (),
    explicit_currency: str | None = None,
    explicit_industry: str | None = None,
    explicit_objective: str | None = None,
    cta: str | None = None,
    messaging_destinations: Sequence[str] = (),
    publisher_platforms: Sequence[str] = (),
    text_signals: Sequence[str] = (),
    observed_ads_in_group: int = 1,
    has_eu_reach: bool = False,
) -> ResolvedAdAnalyticsContext | None:
    """Resolve an exact, non-fabricated MetricComparisonContext for one stored advertisement."""
    if not source_provider or not platform:
        return None
    normalized_platform = platform.strip().lower()
    if not _PLATFORM_RE.fullmatch(normalized_platform):
        return None
    geo_scope = _resolve_geographic_scope(country_code, has_eu_reach=has_eu_reach)
    if geo_scope is None:
        return None

    if evaluated_at.tzinfo is None or evaluated_at.utcoffset() is None:
        return None
    evaluated_at_utc = evaluated_at.astimezone(UTC)
    observed_date = evaluated_at_utc.date()
    running_days = compute_running_days(
        status=status,
        start_date=start_date,
        end_date=end_date,
        evaluated_at=evaluated_at_utc,
        status_observed_at=status_observed_at,
        status_freshness_seconds=status_freshness_seconds,
    )
    period_start = (
        start_date
        if running_days is not None and start_date is not None and start_date <= observed_date
        else None
    )
    period_end = None
    if running_days is not None and period_start is not None:
        period_end = end_date if status.strip().casefold() == "inactive" else observed_date
        if period_end is None or period_end < period_start or period_end > observed_date:
            period_end = None
    normalized_media = _normalize_media_type(media_type, creative_media_types)
    ad_objective, objective_inferred = infer_ad_objective(
        explicit_objective=explicit_objective,
        cta=cta,
        messaging_destinations=messaging_destinations,
    )
    industry, industry_inferred = infer_industry_from_benchmarks(
        explicit_industry=explicit_industry,
        text_signals=text_signals,
        geographic_scope=geo_scope,
        platform=normalized_platform,
        benchmarks=benchmarks,
        evaluated_at=evaluated_at,
    )
    currency, currency_inferred = resolve_currency_for_scope(
        explicit_currency=explicit_currency,
        geographic_scope=geo_scope,
        platform=normalized_platform,
        benchmarks=benchmarks,
        evaluated_at=evaluated_at,
    )
    placements = {item.strip().lower() for item in publisher_platforms if item.strip()}
    primary_placement = next(iter(placements)) if len(placements) == 1 else None
    scope = MetricScope(
        geographic_scope=geo_scope,
        platform=normalized_platform,
        media_type=normalized_media,
        industry=industry,
        ad_objective=ad_objective,
        period_start=period_start,
        period_end=period_end,
    )
    if not scope.is_comparable:
        return None
    context = MetricComparisonContext(
        source_provider=source_provider,
        metric_scope=scope,
        currency=currency,
    )
    return ResolvedAdAnalyticsContext(
        context=context,
        running_days=running_days,
        observed_ads_in_group=max(1, observed_ads_in_group),
        publisher_platform=primary_placement,
        industry_inferred=industry_inferred,
        objective_inferred=objective_inferred,
        currency_inferred=currency_inferred,
    )
