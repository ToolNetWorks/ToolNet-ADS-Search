"""Meta Marketing Insights API client for authorized ad accounts."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import httpx

from backend.app.core.config import Settings, get_settings
from backend.app.services.marketing.schemas import (
    AdAccountInsightsRequest,
    AdAccountInsightsResponse,
    InsightDataPoint,
    InsightMetric,
    InsightBreakdown,
    DatePreset,
    TimeIncrement,
    ObservedCampaignPerformance,
    CampaignPerformanceSummary,
    CalibrationRequest,
    CalibrationResult,
)


class MarketingAPIError(Exception):
    """Raised when Marketing API returns an error."""

    def __init__(
        self,
        message: str,
        *,
        error_code: int | None = None,
        error_subcode: int | None = None,
        error_type: str | None = None,
        fbtrace_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.error_subcode = error_subcode
        self.error_type = error_type
        self.fbtrace_id = fbtrace_id


@dataclass(slots=True)
class _RateLimitState:
    """Track rate limit state for an access token."""

    calls_made: int = 0
    window_start: float = 0.0
    limit: int = 200  # Default per-hour limit for Marketing API
    window_seconds: int = 3600

    def can_make_call(self) -> bool:
        now = time.time()
        if now - self.window_start >= self.window_seconds:
            self.calls_made = 0
            self.window_start = now
        return self.calls_made < self.limit

    def record_call(self) -> None:
        self.calls_made += 1

    def wait_time(self) -> float:
        if self.can_make_call():
            return 0.0
        return self.window_start + self.window_seconds - time.time()


class MarketingAPIClient:
    """
    Async client for Meta Marketing Insights API.

    Collects real performance data from authorized ad accounts for benchmark calibration.
    Only works with ad accounts the authenticated user has MANAGE or ADVERTISE permission on.
    """

    BASE_URL = "https://graph.facebook.com"

    def __init__(
        self,
        *,
        access_token: str,
        api_version: str = "v27.0",
        timeout: float = 60.0,
        max_retries: int = 3,
        rate_limit_per_hour: int = 200,
    ) -> None:
        self.access_token = access_token
        self.api_version = api_version
        self.timeout = timeout
        self.max_retries = max_retries
        self._rate_limit = _RateLimitState(limit=rate_limit_per_hour)
        self._client: httpx.AsyncClient | None = None

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "MarketingAPIClient":
        """Create client from application settings."""
        cfg = settings or get_settings()
        if not cfg.has_facebook_api_token:
            raise MarketingAPIError("Facebook API token not configured")
        return cls(
            access_token=cfg.facebook_api_token.get_secret_value(),
            api_version=cfg.meta_api_version,
            timeout=cfg.facebook_api_timeout,
        )

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=f"{self.BASE_URL}/{self.api_version}",
                timeout=httpx.Timeout(self.timeout),
                headers={"Authorization": f"Bearer {self.access_token}"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> "MarketingAPIClient":
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.aclose()

    def _wait_for_rate_limit(self) -> None:
        """Block until rate limit allows a call."""
        wait = self._rate_limit.wait_time()
        if wait > 0:
            time.sleep(wait)

    async def _make_request(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Make HTTP request with retry and rate limiting."""
        self._wait_for_rate_limit()
        client = await self._ensure_client()
        url = endpoint
        request_params = params or {}
        request_params["access_token"] = self.access_token

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                self._rate_limit.record_call()
                response = await client.request(
                    method, url, params=request_params, json=json_body
                )
                response.raise_for_status()
                data = response.json()

                # Check for API errors in successful HTTP responses
                if "error" in data:
                    err = data["error"]
                    raise MarketingAPIError(
                        err.get("message", "Unknown API error"),
                        error_code=err.get("code"),
                        error_subcode=err.get("error_subcode"),
                        error_type=err.get("type"),
                        fbtrace_id=err.get("fbtrace_id"),
                    )
                return data
            except httpx.HTTPStatusError as e:
                last_error = e
                if e.response.status_code == 429:
                    # Rate limited - wait and retry
                    retry_after = int(e.response.headers.get("Retry-After", "60"))
                    await asyncio.sleep(min(retry_after, 300))
                    continue
                if 500 <= e.response.status_code < 600:
                    # Server error - retry with backoff
                    await asyncio.sleep(2**attempt)
                    continue
                # Client error - don't retry
                try:
                    err_data = e.response.json()
                    err = err_data.get("error", {})
                    raise MarketingAPIError(
                        err.get("message", str(e)),
                        error_code=err.get("code"),
                        error_subcode=err.get("error_subcode"),
                        error_type=err.get("type"),
                        fbtrace_id=err.get("fbtrace_id"),
                    )
                except json.JSONDecodeError:
                    raise MarketingAPIError(f"HTTP {e.response.status_code}: {e.response.text}")
            except (httpx.RequestError, httpx.TimeoutException) as e:
                last_error = e
                if attempt < self.max_retries:
                    await asyncio.sleep(2**attempt)
                    continue
        raise MarketingAPIError(f"Request failed after {self.max_retries + 1} attempts: {last_error}")

    async def get_ad_account_insights(
        self, request: AdAccountInsightsRequest
    ) -> AdAccountInsightsResponse:
        """
        Get insights for an ad account.

        Requires ads_read or ads_management permission on the account.
        """
        params: dict[str, Any] = {
            "fields": ",".join(request.metrics),
            "level": request.level,
            "limit": request.limit,
        }

        if request.breakdowns:
            params["breakdowns"] = ",".join(request.breakdowns)

        if request.date_preset:
            params["date_preset"] = request.date_preset
        else:
            params["time_range"] = json.dumps(
                {"since": request.since.isoformat(), "until": request.until.isoformat()}
            )

        if request.time_increment:
            params["time_increment"] = request.time_increment

        if request.filtering:
            params["filtering"] = json.dumps(request.filtering)

        endpoint = f"{request.account_id}/insights"
        data = await self._make_request("GET", endpoint, params=params)

        # Parse response into structured data
        insights = []
        for item in data.get("data", []):
            insight = self._parse_insight_item(item, request.metrics, request.breakdowns)
            insights.append(insight)

        return AdAccountInsightsResponse(
            data=tuple(insights),
            paging=data.get("paging", {}),
            summary=data.get("summary", {}),
            account_id=request.account_id,
            requested_metrics=request.metrics,
            requested_breakdowns=request.breakdowns,
            date_preset=request.date_preset,
            since=request.since,
            until=request.until,
            time_increment=request.time_increment,
            level=request.level,
        )

    def _parse_insight_item(
        self,
        item: dict[str, Any],
        metrics: tuple[InsightMetric, ...],
        breakdowns: tuple[InsightBreakdown, ...],
    ) -> InsightDataPoint:
        """Parse a single insight item from API response."""
        # Parse dates
        date_start = date.fromisoformat(item.get("date_start", item.get("date_stop", "")))
        date_stop = date.fromisoformat(item.get("date_stop", item.get("date_start", "")))

        # Helper to safely get decimal values
        def get_decimal(key: str) -> Decimal | None:
            val = item.get(key)
            if val is None or val == "":
                return None
            try:
                return Decimal(str(val))
            except Exception:
                return None

        def get_int(key: str) -> int | None:
            val = item.get(key)
            if val is None or val == "":
                return None
            try:
                return int(val)
            except Exception:
                return None

        return InsightDataPoint(
            date_start=date_start,
            date_stop=date_stop,
            campaign_id=item.get("campaign_id"),
            campaign_name=item.get("campaign_name"),
            adset_id=item.get("adset_id"),
            adset_name=item.get("adset_name"),
            ad_id=item.get("ad_id"),
            ad_name=item.get("ad_name"),
            spend=get_decimal("spend") or Decimal(0),
            impressions=get_int("impressions") or 0,
            reach=get_int("reach"),
            frequency=get_decimal("frequency"),
            clicks=get_int("clicks") or 0,
            ctr=get_decimal("ctr"),
            cpc=get_decimal("cpc"),
            cpm=get_decimal("cpm"),
            conversions=get_int("conversions") or 0,
            conversion_rate=get_decimal("conversion_rate"),
            cost_per_conversion=get_decimal("cost_per_conversion"),
            video_plays=get_int("video_plays"),
            video_p25=get_int("video_p25_watched_actions"),
            video_p50=get_int("video_p50_watched_actions"),
            video_p75=get_int("video_p75_watched_actions"),
            video_p100=get_int("video_p100_watched_actions"),
            video_thruplay=get_int("video_thruplay_watched_actions"),
            video_avg_time=get_decimal("video_avg_time_watched_actions"),
            engagement=get_int("engagement"),
            post_engagement=get_int("post_engagement"),
            page_engagement=get_int("page_engagement"),
            link_clicks=get_int("link_clicks"),
            outbound_clicks=get_int("outbound_clicks"),
            landing_page_views=get_int("landing_page_views"),
            purchases=get_int("purchases"),
            purchase_value=get_decimal("purchase_value"),
            add_to_cart=get_int("add_to_cart"),
            initiate_checkout=get_int("initiate_checkout"),
            leads=get_int("leads"),
            complete_registration=get_int("complete_registration"),
            contact=get_int("contact"),
            customize_product=get_int("customize_product"),
            donate=get_int("donate"),
            find_location=get_int("find_location"),
            schedule=get_int("schedule"),
            start_trial=get_int("start_trial"),
            submit_application=get_int("submit_application"),
            subscribe=get_int("subscribe"),
            age=item.get("age"),
            gender=item.get("gender"),
            country=item.get("country"),
            region=item.get("region"),
            impression_device=item.get("impression_device"),
            publisher_platform=item.get("publisher_platform"),
            platform_position=item.get("platform_position"),
            device_platform=item.get("device_platform"),
            product_id=item.get("product_id"),
        )

    async def get_campaign_performance(
        self,
        account_id: str,
        since: date,
        until: date,
        currency: str,
        min_spend: Decimal = Decimal(0),
        min_impressions: int = 0,
    ) -> tuple[ObservedCampaignPerformance, ...]:
        """
        Get campaign-level performance for calibration.

        Aggregates daily data into campaign-period observations.
        """
        request = AdAccountInsightsRequest(
            account_id=account_id,
            metrics=(
                InsightMetric.SPEND,
                InsightMetric.IMPRESSIONS,
                InsightMetric.REACH,
                InsightMetric.FREQUENCY,
                InsightMetric.CLICKS,
                InsightMetric.CTR,
                InsightMetric.CPC,
                InsightMetric.CPM,
                InsightMetric.CONVERSIONS,
                InsightMetric.CONVERSION_RATE,
                InsightMetric.COST_PER_CONVERSION,
                InsightMetric.VIDEO_PLAYS,
                InsightMetric.VIDEO_P25,
                InsightMetric.VIDEO_P50,
                InsightMetric.VIDEO_P75,
                InsightMetric.VIDEO_P100,
                InsightMetric.VIDEO_THROUGHPLAY,
                InsightMetric.VIDEO_AVG_TIME,
                InsightMetric.ENGAGEMENT,
                InsightMetric.POST_ENGAGEMENT,
                InsightMetric.PAGE_ENGAGEMENT,
                InsightMetric.LINK_CLICKS,
                InsightMetric.OUTBOUND_CLICKS,
                InsightMetric.LANDING_PAGE_VIEWS,
                InsightMetric.PURCHASES,
                InsightMetric.PURCHASE_VALUE,
                InsightMetric.ADD_TO_CART,
                InsightMetric.INITIATE_CHECKOUT,
                InsightMetric.LEADS,
                InsightMetric.COMPLETE_REGISTRATION,
                InsightMetric.CONTACT,
                InsightMetric.CUSTOMIZE_PRODUCT,
                InsightMetric.DONATE,
                InsightMetric.FIND_LOCATION,
                InsightMetric.SCHEDULE,
                InsightMetric.START_TRIAL,
                InsightMetric.SUBMIT_APPLICATION,
                InsightMetric.SUBSCRIBE,
            ),
            breakdowns=(InsightBreakdown.PUBLISHER_PLATFORM, InsightBreakdown.PLATFORM_POSITION),
            since=since,
            until=until,
            time_increment=TimeIncrement.ALL_DAYS,
            level="campaign",
            filtering=[
                {"field": "spend", "operator": "GREATER_THAN", "value": str(min_spend)},
                {"field": "impressions", "operator": "GREATER_THAN", "value": str(min_impressions)},
            ],
        )

        response = await self.get_ad_account_insights(request)

        # Aggregate by campaign
        campaign_map: dict[str, list[InsightDataPoint]] = {}
        for point in response.data:
            if point.campaign_id:
                campaign_map.setdefault(point.campaign_id, []).append(point)

        performances: list[ObservedCampaignPerformance] = []
        for campaign_id, points in campaign_map.items():
            if not points:
                continue

            # Aggregate across days
            total_spend = sum((p.spend for p in points), start=Decimal(0))
            total_impressions = sum(p.impressions for p in points)
            total_clicks = sum(p.clicks for p in points)
            total_conversions = sum(p.conversions for p in points)

            # Get reach - use max if available (not sum, to avoid double-counting)
            reaches = [p.reach for p in points if p.reach is not None]
            max_reach = max(reaches) if reaches else None

            # Get first point for metadata
            first = points[0]

            perf = ObservedCampaignPerformance(
                campaign_id=campaign_id,
                campaign_name=first.campaign_name,
                date_start=min(p.date_start for p in points),
                date_end=max(p.date_stop for p in points),
                currency=currency,
                spend=total_spend,
                impressions=total_impressions,
                reach=max_reach,
                clicks=total_clicks if total_clicks > 0 else None,
                conversions=total_conversions if total_conversions > 0 else None,
                publisher_platform=first.publisher_platform,
                platform_position=first.platform_position,
            )
            performances.append(perf)

        return tuple(performances)

    async def get_account_campaigns(
        self, account_id: str, since: date, until: date
    ) -> list[dict[str, Any]]:
        """Get list of campaigns with basic metadata."""
        params = {
            "fields": "id,name,objective,buying_type,bid_strategy,status,created_time,updated_time",
            "limit": 1000,
        }
        # Add effective_status filter for active campaigns in period
        data = await self._make_request("GET", f"{account_id}/campaigns", params=params)
        return data.get("data", [])

    async def verify_account_access(self, account_id: str) -> bool:
        """Verify the token has access to the ad account."""
        try:
            data = await self._make_request("GET", account_id, params={"fields": "id,name,account_status,currency,business"})
            return "id" in data
        except MarketingAPIError:
            return False


class MarketingCalibrationService:
    """
    Service to calibrate benchmarks from Marketing API observed data.

    Transforms authorized campaign performance into benchmark records.
    """

    def __init__(
        self,
        *,
        client: MarketingAPIClient | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.client = client
        self.settings = settings or get_settings()
        self._owned_client: MarketingAPIClient | None = None

    async def _get_client(self) -> MarketingAPIClient:
        if self.client is not None:
            return self.client
        if self._owned_client is None:
            self._owned_client = MarketingAPIClient.from_settings(self.settings)
        return self._owned_client

    async def aclose(self) -> None:
        if self._owned_client is not None:
            await self._owned_client.aclose()
            self._owned_client = None

    async def calibrate_from_accounts(
        self, request: CalibrationRequest
    ) -> CalibrationResult:
        """
        Calibrate benchmarks from multiple ad accounts.

        Collects campaign performance and produces weighted benchmarks.
        """
        calibration_id = UUID(bytes=bytes.fromhex("0" * 32))  # Will be replaced by DB
        started_at = datetime.utcnow()

        client = await self._get_client()
        all_performances: list[ObservedCampaignPerformance] = []
        accounts_processed = 0

        for account_id in request.account_ids:
            # Verify access
            has_access = await client.verify_account_access(account_id)
            if not has_access:
                continue

            try:
                performances = await client.get_campaign_performance(
                    account_id=account_id,
                    since=request.since,
                    until=request.until,
                    currency=request.currency,
                    min_spend=request.min_campaign_spend,
                    min_impressions=request.min_campaign_impressions,
                )
                all_performances.extend(performances)
                accounts_processed += 1
            except MarketingAPIError:
                # Log and continue with other accounts
                continue

        # Build calibration summary
        summary = self._build_calibration_summary(
            performances=all_performances,
            currency=request.currency,
            country=request.country,
            industry=request.industry,
            objective=request.objective,
            publisher_platform=request.publisher_platform,
            media_type=request.media_type,
            require_reported_reach=request.require_reported_reach,
        )

        result = CalibrationResult(
            calibration_id=calibration_id,
            requested_at=started_at,
            completed_at=datetime.utcnow(),
            status="completed",
            account_ids=request.account_ids,
            observations_count=len(all_performances),
            benchmarks_created=0,  # Will be set by persistence layer
            benchmarks_updated=0,
            calibration_summary=summary,
        )

        return result

    def _build_calibration_summary(
        self,
        performances: list[ObservedCampaignPerformance],
        currency: str,
        country: str | None,
        industry: str | None,
        objective: str | None,
        publisher_platform: str | None,
        media_type: Literal["image", "video", "mixed"] | None,
        require_reported_reach: bool,
    ) -> CampaignPerformanceSummary:
        """Build weighted calibration summary from performances."""
        if not performances:
            return CampaignPerformanceSummary(
                currency=currency,
                observation_start=date.today(),
                observation_end=date.today(),
                observation_days=0,
                total_campaigns=0,
                total_spend=Decimal(0),
                total_impressions=0,
                sample_size=0,
                confidence_level="unavailable",
                warnings=("No campaign data collected",),
                methodology=(),
            )

        # Filter valid performances
        valid = [
            p for p in performances
            if p.impressions > 0 and p.spend > 0
        ]

        if not valid:
            return CampaignPerformanceSummary(
                currency=currency,
                observation_start=min(p.date_start for p in performances),
                observation_end=max(p.date_end for p in performances),
                observation_days=(max(p.date_end for p in performances) - min(p.date_start for p in performances)).days + 1,
                total_campaigns=len(performances),
                total_spend=sum((p.spend for p in performances), start=Decimal(0)),
                total_impressions=sum(p.impressions for p in performances),
                sample_size=0,
                confidence_level="unavailable",
                warnings=("No campaigns with positive spend and impressions",),
                methodology=(),
            )

        # Weighted calculations
        total_spend = sum((p.spend for p in valid), start=Decimal(0))
        total_impressions = sum(p.impressions for p in valid)
        total_clicks = sum((p.clicks or 0) for p in valid)
        total_conversions = sum((p.conversions or 0) for p in valid)

        # Reach handling - strict
        reaches = [p.reach for p in valid if p.reach is not None and p.reach > 0]
        valid_reach = max(reaches) if reaches else None  # Not sum, max to avoid double-counting
        if require_reported_reach and not reaches:
            valid_reach = None

        # Weighted metrics
        weighted_cpm = (total_spend / Decimal(total_impressions)) * Decimal(1000) if total_impressions > 0 else None
        weighted_ctr = Decimal(total_clicks) / Decimal(total_impressions) if total_impressions > 0 and total_clicks > 0 else None
        weighted_cpc = total_spend / Decimal(total_clicks) if total_clicks > 0 else None
        weighted_frequency = Decimal(total_impressions) / Decimal(valid_reach) if valid_reach and valid_reach > 0 else None
        weighted_conversion_rate = Decimal(total_conversions) / Decimal(valid_reach) if valid_reach and valid_reach > 0 and total_conversions > 0 else None
        weighted_cost_per_conversion = total_spend / Decimal(total_conversions) if total_conversions > 0 else None

        # Confidence assessment
        observation_days = (max(p.date_end for p in valid) - min(p.date_start for p in valid)).days + 1
        if observation_days < 3:
            confidence: Literal["high", "medium", "low", "unavailable"] = "low"
        elif observation_days <= 7:
            confidence = "medium" if total_impressions >= 25000 and (total_conversions or 0) >= 20 else "low"
        elif total_impressions >= 50000 and weighted_cpm is not None:
            confidence = "high"
        elif total_impressions >= 10000:
            confidence = "medium"
        else:
            confidence = "low"

        warnings = []
        if observation_days < 3:
            warnings.append(f"Very short observation window ({observation_days} days): high variance")
        if valid_reach is None and require_reported_reach:
            warnings.append("No valid reach reported; frequency and conversion rate unavailable")

        return CampaignPerformanceSummary(
            currency=currency,
            observation_start=min(p.date_start for p in valid),
            observation_end=max(p.date_end for p in valid),
            observation_days=observation_days,
            total_campaigns=len(valid),
            total_spend=total_spend,
            total_impressions=total_impressions,
            total_reach=valid_reach,
            total_clicks=total_clicks if total_clicks > 0 else None,
            total_conversions=total_conversions if total_conversions > 0 else None,
            weighted_cpm=weighted_cpm,
            weighted_ctr=weighted_ctr,
            weighted_cpc=weighted_cpc,
            weighted_frequency=weighted_frequency,
            weighted_conversion_rate=weighted_conversion_rate,
            weighted_cost_per_conversion=weighted_cost_per_conversion,
            sample_size=len(valid),
            confidence_level=confidence,
            warnings=tuple(warnings),
            methodology=(
                "CPM = ΣSpend / ΣImpressions × 1000 (spend-weighted, not simple average)",
                "CTR = ΣClicks / ΣImpressions; CPC = ΣSpend / ΣClicks",
                "Frequency = ΣImpressions / Valid Reach (max unique reach, not summed daily)",
                "CVR = ΣConversions / Valid Reach (requires all campaigns report conversions)",
            ),
        )