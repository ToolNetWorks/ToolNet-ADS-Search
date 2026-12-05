"""Ad tracking, running duration, creative group & entity growth history service."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import DatabaseError
from backend.app.db.session import session_transaction
from backend.app.models.duplicate import DUPLICATE_ALGORITHM_VERSION
from backend.app.repositories.fanpages import FanpageRepository
from backend.app.repositories.history import (
    DailyGrowthMetricRow,
    HistoryRepository,
    WindowGrowthSummaryRow,
)
from backend.app.services.analytics.domain.exceptions import (
    ExcludedDomainError,
    InvalidDomainInputError,
)
from backend.app.services.analytics.history.duration import (
    compute_running_duration,
    resolve_report_date,
)
from backend.app.services.analytics.history.exceptions import (
    HistoryTargetNotFoundError,
    InvalidHistoryQueryError,
)
from backend.app.services.analytics.history.growth import (
    ResolvedHistoryWindow,
    build_period_comparison,
    evaluate_data_coverage,
    resolve_history_window,
)
from backend.app.services.analytics.history.schemas import (
    AdSnapshotEvent,
    AdvertisementHistory,
    ComparisonScopeSpec,
    CreativeGroupHistory,
    DailyTimelinePoint,
    DataCoverage,
    DomainHistory,
    FanpageHistory,
    FanpageMetadataPoint,
    GrowthOverview,
    GrowthSummaryMetrics,
    HistoryProvenanceMetadata,
    HistoryWindowPreset,
    PeriodComparison,
)
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.utils.domain_normalization import inspect_domain_or_url_input

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _SnapshotCursorPayload(BaseModel):
    v: int
    ad_id: UUID
    observed_at: datetime
    id: UUID


class AdGrowthHistoryService:
    """Query immutable ad tracking timelines & entity growth (no Gateway/AI/HTTP)."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._clock = clock or _utc_now

    async def get_advertisement_history(
        self,
        *,
        advertisement_id: UUID | None = None,
        platform: str = "meta",
        library_id: str | None = None,
        window: HistoryWindowPreset = "30d",
        start_date: date | None = None,
        end_date: date | None = None,
        timezone_name: str = "UTC",
        page_size: int = 200,
        cursor: str | None = None,
    ) -> AdvertisementHistory:
        """Return chronological snapshots, creative groups, duration & coverage for one ad."""

        if advertisement_id is None and (
            not isinstance(library_id, str) or not library_id.strip()
        ):
            raise InvalidHistoryQueryError()
        if not isinstance(platform, str) or not platform.strip():
            raise InvalidHistoryQueryError()
        if page_size < 1 or page_size > 500:
            raise InvalidHistoryQueryError()

        now_utc = self._clock().astimezone(UTC)
        report_date, cutoff_utc, tz_clean = resolve_report_date(
            now_utc, timezone_name=timezone_name
        )
        resolved = resolve_history_window(
            window_preset=window,
            start_date=start_date,
            end_date=end_date,
            as_of_date=report_date,
        )
        cursor_obs_at: datetime | None = None
        cursor_row_id: UUID | None = None
        if cursor is not None:
            decoded_cursor = _decode_snapshot_cursor(
                cursor, expected_ad_id=advertisement_id
            )
            cursor_obs_at = decoded_cursor.observed_at
            cursor_row_id = decoded_cursor.id

        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise HistoryTargetNotFoundError()
        country_map = self.policy_registry.allowed_countries_by_provider()

        plat_clean = platform.strip().casefold()
        lib_clean = library_id.strip() if isinstance(library_id, str) else None

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = HistoryRepository(session)
                    baseline = await repo.get_authorized_ad_baseline(
                        advertisement_id=advertisement_id,
                        platform=plat_clean,
                        library_id=lib_clean,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        algorithm_version=DUPLICATE_ALGORITHM_VERSION,
                    )
                    if baseline is None:
                        raise HistoryTargetNotFoundError()

                    if (
                        cursor is not None
                        and advertisement_id is None
                    ):
                        # Validate cursor against resolved advertisement_id too.
                        decoded_cursor = _decode_snapshot_cursor(
                            cursor, expected_ad_id=baseline.id
                        )
                        cursor_obs_at = decoded_cursor.observed_at
                        cursor_row_id = decoded_cursor.id

                    span_end = (
                        min(baseline.end_date, report_date)
                        if baseline.end_date is not None
                        else report_date
                    )
                    earliest_obs, latest_conf, active_dates = (
                        await repo.get_advertisement_observation_anchors(
                            baseline.id,
                            active_span_start=baseline.start_date,
                            active_span_end=span_end,
                            permitted_providers=permitted,
                        )
                    )
                    snaps, has_more = await repo.fetch_ad_snapshots_in_window(
                        baseline.id,
                        window_start=resolved.current_start,
                        window_end=resolved.current_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        page_size=page_size,
                        cursor_observed_at=cursor_obs_at,
                        cursor_id=cursor_row_id,
                    )
        except (HistoryTargetNotFoundError, InvalidHistoryQueryError):
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        duration = compute_running_duration(
            status=baseline.status,
            start_date=baseline.start_date,
            end_date=baseline.end_date,
            as_of=cutoff_utc,
            status_observed_at=latest_conf,
            status_freshness_seconds=self.settings.local_search_freshness_seconds,
            verified_active_dates=active_dates,
        )
        observed_dates = sorted({s.snapshot_date for s in snaps})
        coverage = evaluate_data_coverage(
            window_start=resolved.current_start,
            window_end=resolved.current_end,
            observed_dates=observed_dates,
        )
        latest_snap_obs = (
            max(s.observed_at for s in snaps) if snaps else latest_conf
        )
        events = [
            AdSnapshotEvent(
                snapshot_id=s.snapshot_id,
                snapshot_date=s.snapshot_date,
                observed_at=s.observed_at,
                last_confirmed_at=s.last_confirmed_at,
                confirmation_count=s.confirmation_count,
                source_updated_at=s.source_updated_at,
                provider=s.provider,
                page_id=s.page_id,
                status=cast(Literal["active", "inactive", "paused", "unknown"], s.status),
                start_date=s.start_date,
                end_date=s.end_date,
                impressions_min=s.impressions_min,
                impressions_max=s.impressions_max,
                creative_count=s.creative_count,
                creative_signature=s.creative_signature,
                verified_domains=list(s.verified_domains),
                creative_group_id=s.creative_group_id,
                creative_group_key=s.creative_group_key,
                creative_group_classification=s.creative_group_classification,
                creative_group_member_count=s.creative_group_member_count,
                observed_scope=s.observed_scope,
                data_quality=s.data_quality,
                evidence=s.evidence,
            )
            for s in snaps
        ]
        next_cursor = (
            _encode_snapshot_cursor(
                ad_id=baseline.id,
                observed_at=snaps[-1].observed_at,
                row_id=snaps[-1].snapshot_id,
            )
            if has_more and snaps
            else None
        )
        provenance = _build_provenance(
            permitted=permitted,
            cutoff_utc=cutoff_utc,
            report_date=report_date,
            tz_clean=tz_clean,
            latest_obs=latest_snap_obs,
            latest_conf=latest_conf,
            coverage=coverage,
            methodology=(
                "Point-in-time verified observations deduplicated per (ad, provider, day, state); "
                "calendar running duration separates source start_date from system first_seen_at."
            ),
        )
        return AdvertisementHistory(
            advertisement_id=baseline.id,
            platform=baseline.platform,
            library_id=baseline.library_id,
            page_id=baseline.page_id,
            page_name=baseline.page_name,
            title=baseline.title,
            current_status=cast(
                Literal["active", "inactive", "paused", "unknown"], baseline.status
            ),
            start_date=baseline.start_date,
            end_date=baseline.end_date,
            first_seen_at=baseline.first_seen_at,
            last_seen_at=baseline.last_seen_at,
            earliest_verified_observed_at=earliest_obs,
            latest_observation_at=latest_snap_obs,
            latest_confirmed_at=latest_conf,
            providers=list(baseline.providers),
            verified_domains=list(baseline.verified_domains),
            current_creative_count=baseline.current_creative_count,
            current_creative_group_id=baseline.current_creative_group_id,
            duration=duration,
            snapshots=events,
            returned_snapshot_count=len(events),
            has_more_snapshots=has_more,
            next_snapshot_cursor=next_cursor,
            data_coverage=coverage,
            missing_observation_dates=coverage.missing_observation_dates,
            provenance=provenance,
        )

    async def get_creative_group_history(
        self,
        *,
        group_id: UUID | None = None,
        group_key: str | None = None,
        window: HistoryWindowPreset = "7d",
        start_date: date | None = None,
        end_date: date | None = None,
        timezone_name: str = "UTC",
    ) -> CreativeGroupHistory:
        """Return immutable point-in-time timeline & growth metrics for a creative group."""

        if group_id is None and (not isinstance(group_key, str) or not group_key.strip()):
            raise InvalidHistoryQueryError()

        now_utc = self._clock().astimezone(UTC)
        report_date, cutoff_utc, tz_clean = resolve_report_date(
            now_utc, timezone_name=timezone_name
        )
        resolved = resolve_history_window(
            window_preset=window,
            start_date=start_date,
            end_date=end_date,
            as_of_date=report_date,
        )
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise HistoryTargetNotFoundError()
        country_map = self.policy_registry.allowed_countries_by_provider()
        key_clean = group_key.strip() if isinstance(group_key, str) else None

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = HistoryRepository(session)
                    meta, curr_rows, curr_sum = await repo.fetch_creative_group_history(
                        group_id=group_id,
                        group_key=key_clean,
                        start_date=resolved.current_start,
                        end_date=resolved.current_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                    )
                    if meta is None:
                        raise HistoryTargetNotFoundError()
                    _, base_rows, base_sum = await repo.fetch_creative_group_history(
                        group_id=group_id,
                        group_key=key_clean,
                        start_date=resolved.baseline_start,
                        end_date=resolved.baseline_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                    )
        except (HistoryTargetNotFoundError, InvalidHistoryQueryError):
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        entity_key = str(group_id or meta.group_key)
        built = _assemble_growth_response_parts(
            entity_type="creative_group",
            entity_key=entity_key,
            resolved=resolved,
            curr_rows=curr_rows,
            curr_sum=curr_sum,
            base_rows=base_rows,
            base_sum=base_sum,
            permitted=permitted,
            cutoff_utc=cutoff_utc,
            report_date=report_date,
            tz_clean=tz_clean,
            platform=None,
            country=None,
            methodology=(
                "Point-in-time creative group snapshots preserve historical cluster membership "
                "even across subsequent merges or splits; policy-revoked members are fail-closed."
            ),
        )
        return CreativeGroupHistory(
            group_id=meta.group_id,
            group_key=meta.group_key,
            classification=meta.classification,
            media_type=meta.media_type,
            algorithm_version=meta.algorithm_version,
            window_preset=resolved.preset,
            summary=built.summary,
            daily_timeline=built.timeline,
            period_comparison=built.period_comparison,
            snapshot_comparison=built.snapshot_comparison,
            data_coverage=built.coverage,
            missing_observation_dates=built.coverage.missing_observation_dates,
            latest_observation_at=built.latest_observed_at,
            provenance=built.provenance,
        )

    async def get_fanpage_history(
        self,
        *,
        page_id: str,
        platform: str = "meta",
        window: HistoryWindowPreset = "7d",
        start_date: date | None = None,
        end_date: date | None = None,
        timezone_name: str = "UTC",
    ) -> FanpageHistory:
        """Return historical growth and metadata snapshots for `(platform, page_id)`."""

        if not isinstance(page_id, str) or not page_id.strip():
            raise InvalidHistoryQueryError()
        if not isinstance(platform, str) or not platform.strip():
            raise InvalidHistoryQueryError()

        pid = page_id.strip()
        plat = platform.strip().casefold()
        now_utc = self._clock().astimezone(UTC)
        report_date, cutoff_utc, tz_clean = resolve_report_date(
            now_utc, timezone_name=timezone_name
        )
        resolved = resolve_history_window(
            window_preset=window,
            start_date=start_date,
            end_date=end_date,
            as_of_date=report_date,
        )
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise HistoryTargetNotFoundError()
        country_map = self.policy_registry.allowed_countries_by_provider()

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    fp_row = await FanpageRepository(session).get_authorized_by_page_id(
                        pid,
                        platform=plat,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                    )
                    if fp_row is None:
                        raise HistoryTargetNotFoundError()
                    repo = HistoryRepository(session)
                    curr_rows, curr_sum = await repo.fetch_ad_scoped_history(
                        start_date=resolved.current_start,
                        end_date=resolved.current_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        page_identity=(plat, pid),
                    )
                    base_rows, base_sum = await repo.fetch_ad_scoped_history(
                        start_date=resolved.baseline_start,
                        end_date=resolved.baseline_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        page_identity=(plat, pid),
                    )
                    meta_snaps = await repo.fetch_fanpage_metadata_snapshots(
                        platform=plat,
                        page_id=pid,
                        start_date=resolved.current_start,
                        end_date=resolved.current_end,
                        permitted_providers=permitted,
                    )
        except (HistoryTargetNotFoundError, InvalidHistoryQueryError):
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        built = _assemble_growth_response_parts(
            entity_type="fanpage",
            entity_key=f"{plat}:{pid}",
            resolved=resolved,
            curr_rows=curr_rows,
            curr_sum=curr_sum,
            base_rows=base_rows,
            base_sum=base_sum,
            permitted=permitted,
            cutoff_utc=cutoff_utc,
            report_date=report_date,
            tz_clean=tz_clean,
            platform=plat,
            country=None,
            methodology=(
                "Fanpage daily counts deduplicate multi-provider observations by identity "
                "(platform, library_id); cross-fanpage related ads include shared verified "
                "domains and creative groups under current SourcePolicyRegistry."
            ),
        )
        return FanpageHistory(
            platform=fp_row.platform,
            page_id=fp_row.page_id,
            page_name=fp_row.page_name,
            page_url=fp_row.page_url,
            first_seen_at=fp_row.first_seen_at,
            last_seen_at=fp_row.last_seen_at,
            window_preset=resolved.preset,
            summary=built.summary,
            daily_timeline=built.timeline,
            metadata_snapshots=[
                FanpageMetadataPoint(
                    snapshot_date=m.snapshot_date,
                    observed_at=m.observed_at,
                    last_confirmed_at=m.last_confirmed_at,
                    provider=m.provider,
                    page_name=m.page_name,
                    followers=m.followers,
                    likes=m.likes,
                )
                for m in meta_snaps
            ],
            period_comparison=built.period_comparison,
            snapshot_comparison=built.snapshot_comparison,
            data_coverage=built.coverage,
            missing_observation_dates=built.coverage.missing_observation_dates,
            latest_observation_at=built.latest_observed_at,
            provenance=built.provenance,
        )

    async def get_domain_history(
        self,
        *,
        domain_or_url: str,
        scope: Literal["registrable", "hostname"] = "registrable",
        window: HistoryWindowPreset = "7d",
        start_date: date | None = None,
        end_date: date | None = None,
        timezone_name: str = "UTC",
    ) -> DomainHistory:
        """Return historical growth timeline for a verified product domain."""

        parsed, reason = inspect_domain_or_url_input(domain_or_url)
        if parsed is None:
            if reason == "excluded_domain":
                raise ExcludedDomainError()
            raise InvalidDomainInputError()

        now_utc = self._clock().astimezone(UTC)
        report_date, cutoff_utc, tz_clean = resolve_report_date(
            now_utc, timezone_name=timezone_name
        )
        resolved = resolve_history_window(
            window_preset=window,
            start_date=start_date,
            end_date=end_date,
            as_of_date=report_date,
        )
        permitted = self.policy_registry.storable_providers()
        if not permitted:
            raise HistoryTargetNotFoundError()
        country_map = self.policy_registry.allowed_countries_by_provider()
        host_filter = (
            (parsed.hostname, parsed.canonical_hostname)
            if scope == "hostname" and parsed.is_subdomain
            else ()
        )

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = HistoryRepository(session)
                    dom_meta = await repo.get_authorized_verified_domain_meta(
                        registrable_domain=parsed.registrable_domain,
                        exact_hostnames=host_filter,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                    )
                    if dom_meta is None:
                        raise HistoryTargetNotFoundError()
                    curr_rows, curr_sum = await repo.fetch_ad_scoped_history(
                        start_date=resolved.current_start,
                        end_date=resolved.current_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        verified_domain=(dom_meta.registrable_domain, host_filter),
                    )
                    base_rows, base_sum = await repo.fetch_ad_scoped_history(
                        start_date=resolved.baseline_start,
                        end_date=resolved.baseline_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        verified_domain=(dom_meta.registrable_domain, host_filter),
                    )
        except (
            HistoryTargetNotFoundError,
            InvalidHistoryQueryError,
            ExcludedDomainError,
            InvalidDomainInputError,
        ):
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        built = _assemble_growth_response_parts(
            entity_type="domain",
            entity_key=dom_meta.registrable_domain,
            resolved=resolved,
            curr_rows=curr_rows,
            curr_sum=curr_sum,
            base_rows=base_rows,
            base_sum=base_sum,
            permitted=permitted,
            cutoff_utc=cutoff_utc,
            report_date=report_date,
            tz_clean=tz_clean,
            platform=None,
            country=None,
            methodology=(
                "Verified domain timeline tracks authorized ad snapshots linked to verified "
                "product domains only; social/shortener/tracking hosts are excluded."
            ),
        )
        return DomainHistory(
            registrable_domain=dom_meta.registrable_domain,
            verified_hostnames=list(dom_meta.verified_hostnames),
            window_preset=resolved.preset,
            summary=built.summary,
            daily_timeline=built.timeline,
            period_comparison=built.period_comparison,
            snapshot_comparison=built.snapshot_comparison,
            data_coverage=built.coverage,
            missing_observation_dates=built.coverage.missing_observation_dates,
            latest_observation_at=built.latest_observed_at,
            provenance=built.provenance,
        )

    async def get_growth_overview(
        self,
        *,
        window: HistoryWindowPreset = "7d",
        start_date: date | None = None,
        end_date: date | None = None,
        platform: str | None = None,
        country: str | None = None,
        timezone_name: str = "UTC",
    ) -> GrowthOverview:
        """Compute bounded warehouse-wide growth timeline (returns empty safely if DB is empty)."""

        plat_clean = platform.strip().casefold() if isinstance(platform, str) and platform.strip() else None
        country_clean: str | None = None
        if isinstance(country, str) and country.strip():
            candidate = country.strip().upper()
            if candidate != "ALL" and (len(candidate) != 2 or not candidate.isalpha()):
                raise InvalidHistoryQueryError()
            country_clean = None if candidate == "ALL" else candidate

        now_utc = self._clock().astimezone(UTC)
        report_date, cutoff_utc, tz_clean = resolve_report_date(
            now_utc, timezone_name=timezone_name
        )
        resolved = resolve_history_window(
            window_preset=window,
            start_date=start_date,
            end_date=end_date,
            as_of_date=report_date,
        )
        permitted = self.policy_registry.storable_providers()
        country_map = self.policy_registry.allowed_countries_by_provider()

        if not permitted:
            built = _assemble_growth_response_parts(
                entity_type="warehouse",
                entity_key="global",
                resolved=resolved,
                curr_rows=[],
                curr_sum=_zero_summary_row(),
                base_rows=[],
                base_sum=_zero_summary_row(),
                permitted=frozenset(),
                cutoff_utc=cutoff_utc,
                report_date=report_date,
                tz_clean=tz_clean,
                platform=plat_clean,
                country=country_clean,
                methodology="Empty policy registry fails closed with zero observed history.",
            )
            return GrowthOverview(
                platform=plat_clean,
                country=country_clean,
                window_preset=resolved.preset,
                summary=built.summary,
                daily_timeline=built.timeline,
                period_comparison=built.period_comparison,
                snapshot_comparison=built.snapshot_comparison,
                data_coverage=built.coverage,
                missing_observation_dates=built.coverage.missing_observation_dates,
                latest_observation_at=None,
                provenance=built.provenance,
            )

        try:
            async with asyncio.timeout(self.settings.search_db_query_timeout):
                async with self._session_factory() as session:
                    repo = HistoryRepository(session)
                    curr_rows, curr_sum = await repo.fetch_ad_scoped_history(
                        start_date=resolved.current_start,
                        end_date=resolved.current_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        platform=plat_clean,
                        country_code=country_clean,
                    )
                    base_rows, base_sum = await repo.fetch_ad_scoped_history(
                        start_date=resolved.baseline_start,
                        end_date=resolved.baseline_end,
                        permitted_providers=permitted,
                        provider_allowed_countries=country_map,
                        evaluated_at=cutoff_utc,
                        platform=plat_clean,
                        country_code=country_clean,
                    )
        except InvalidHistoryQueryError:
            raise
        except (TimeoutError, SQLAlchemyError):
            raise DatabaseError() from None

        built = _assemble_growth_response_parts(
            entity_type="warehouse",
            entity_key="global",
            resolved=resolved,
            curr_rows=curr_rows,
            curr_sum=curr_sum,
            base_rows=base_rows,
            base_sum=base_sum,
            permitted=permitted,
            cutoff_utc=cutoff_utc,
            report_date=report_date,
            tz_clean=tz_clean,
            platform=plat_clean,
            country=country_clean,
            methodology=(
                "Bounded local warehouse daily timeline deduplicates advertisements per day "
                "and across windows; zero synthetic rows are generated on missing dates."
            ),
        )
        return GrowthOverview(
            platform=plat_clean,
            country=country_clean,
            window_preset=resolved.preset,
            summary=built.summary,
            daily_timeline=built.timeline,
            period_comparison=built.period_comparison,
            snapshot_comparison=built.snapshot_comparison,
            data_coverage=built.coverage,
            missing_observation_dates=built.coverage.missing_observation_dates,
            latest_observation_at=built.latest_observed_at,
            provenance=built.provenance,
        )

    @staticmethod
    def compare_periods(
        *,
        current_metrics: GrowthSummaryMetrics,
        baseline_metrics: GrowthSummaryMetrics,
        current_coverage: DataCoverage,
        baseline_coverage: DataCoverage,
        current_scope: ComparisonScopeSpec,
        baseline_scope: ComparisonScopeSpec,
    ) -> PeriodComparison:
        """Pure comparison enforcing scope compatibility and zero-baseline guards."""

        return build_period_comparison(
            current_metrics=current_metrics,
            baseline_metrics=baseline_metrics,
            current_coverage=current_coverage,
            baseline_coverage=baseline_coverage,
            current_scope=current_scope,
            baseline_scope=baseline_scope,
        )


class _BuiltGrowthParts:
    def __init__(
        self,
        *,
        summary: GrowthSummaryMetrics,
        timeline: list[DailyTimelinePoint],
        coverage: DataCoverage,
        period_comparison: PeriodComparison,
        snapshot_comparison: PeriodComparison,
        latest_observed_at: datetime | None,
        provenance: HistoryProvenanceMetadata,
    ) -> None:
        self.summary = summary
        self.timeline = timeline
        self.coverage = coverage
        self.period_comparison = period_comparison
        self.snapshot_comparison = snapshot_comparison
        self.latest_observed_at = latest_observed_at
        self.provenance = provenance


def _assemble_growth_response_parts(
    *,
    entity_type: Literal["creative_group", "fanpage", "domain", "warehouse"],
    entity_key: str,
    resolved: ResolvedHistoryWindow,
    curr_rows: list[DailyGrowthMetricRow],
    curr_sum: WindowGrowthSummaryRow,
    base_rows: list[DailyGrowthMetricRow],
    base_sum: WindowGrowthSummaryRow,
    permitted: frozenset[str],
    cutoff_utc: datetime,
    report_date: date,
    tz_clean: str,
    platform: str | None,
    country: str | None,
    methodology: str,
) -> _BuiltGrowthParts:
    timeline = [_to_daily_point(row) for row in curr_rows]
    summary = _to_summary_metrics(curr_sum)
    curr_cov = evaluate_data_coverage(
        window_start=resolved.current_start,
        window_end=resolved.current_end,
        observed_dates=[r.snapshot_date for r in curr_rows],
    )
    base_cov = evaluate_data_coverage(
        window_start=resolved.baseline_start,
        window_end=resolved.baseline_end,
        observed_dates=[r.snapshot_date for r in base_rows],
    )
    providers_tuple = tuple(sorted(permitted))
    curr_scope = ComparisonScopeSpec(
        entity_type=entity_type,
        entity_key=entity_key,
        window_days=resolved.window_days,
        platform=platform,
        country=country,
        permitted_providers=providers_tuple,
    )
    base_scope = ComparisonScopeSpec(
        entity_type=entity_type,
        entity_key=entity_key,
        window_days=resolved.window_days,
        platform=platform,
        country=country,
        permitted_providers=providers_tuple,
    )
    period_comp = build_period_comparison(
        current_metrics=summary if curr_cov.observed_days >= 1 else None,
        baseline_metrics=_to_summary_metrics(base_sum) if base_cov.observed_days >= 1 else None,
        current_coverage=curr_cov,
        baseline_coverage=base_cov,
        current_scope=curr_scope,
        baseline_scope=base_scope,
    )

    if len(curr_rows) >= 2:
        first_day = curr_rows[0]
        last_day = curr_rows[-1]
        snap_base_cov = evaluate_data_coverage(
            window_start=first_day.snapshot_date,
            window_end=first_day.snapshot_date,
            observed_dates=[first_day.snapshot_date],
        )
        snap_curr_cov = evaluate_data_coverage(
            window_start=last_day.snapshot_date,
            window_end=last_day.snapshot_date,
            observed_dates=[last_day.snapshot_date],
        )
        snap_comp = build_period_comparison(
            current_metrics=_row_to_summary_metrics(last_day),
            baseline_metrics=_row_to_summary_metrics(first_day),
            current_coverage=snap_curr_cov,
            baseline_coverage=snap_base_cov,
            current_scope=curr_scope.model_copy(update={"window_days": 1}),
            baseline_scope=base_scope.model_copy(update={"window_days": 1}),
        )
    else:
        snap_comp = build_period_comparison(
            current_metrics=None,
            baseline_metrics=None,
            current_coverage=None,
            baseline_coverage=None,
            current_scope=curr_scope.model_copy(update={"window_days": 1}),
            baseline_scope=base_scope.model_copy(update={"window_days": 1}),
        )

    latest_obs = curr_sum.min_observed_at
    if timeline:
        latest_obs = max(point.min_observed_at for point in timeline)
    provenance = _build_provenance(
        permitted=permitted,
        cutoff_utc=cutoff_utc,
        report_date=report_date,
        tz_clean=tz_clean,
        latest_obs=latest_obs,
        latest_conf=curr_sum.max_confirmed_at,
        coverage=curr_cov,
        methodology=methodology,
    )
    return _BuiltGrowthParts(
        summary=summary,
        timeline=timeline,
        coverage=curr_cov,
        period_comparison=period_comp,
        snapshot_comparison=snap_comp,
        latest_observed_at=curr_sum.max_confirmed_at,
        provenance=provenance,
    )


def _build_provenance(
    *,
    permitted: frozenset[str],
    cutoff_utc: datetime,
    report_date: date,
    tz_clean: str,
    latest_obs: datetime | None,
    latest_conf: datetime | None,
    coverage: DataCoverage,
    methodology: str,
) -> HistoryProvenanceMetadata:
    limitations = [
        "Warehouse history reflects collected permitted snapshots only, never full Meta Ads Library volume.",
        "Percentage growth returns null when baseline equals 0 or observation coverage is insufficient.",
        "Newly launched counts use verified source start_date only and never fall back to first_seen_at.",
    ]
    if coverage.has_gaps:
        limitations.append(
            f"{coverage.missing_days} of {coverage.requested_days} day(s) in window have no observations and are not interpolated."
        )
    return HistoryProvenanceMetadata(
        permitted_providers=sorted(permitted),
        report_cutoff_at_utc=cutoff_utc,
        report_cutoff_date=report_date,
        timezone_name=tz_clean,
        latest_observation_at=latest_obs,
        latest_confirmed_at=latest_conf,
        methodology=methodology,
        data_limitations=limitations,
    )


def _to_daily_point(row: DailyGrowthMetricRow) -> DailyTimelinePoint:
    return DailyTimelinePoint(
        snapshot_date=row.snapshot_date,
        observed_ads=row.observed_ads,
        active_ads=row.active_ads,
        stopped_ads=row.stopped_ads,
        unknown_status_ads=row.unknown_status_ads,
        newly_launched_ads=row.newly_launched_ads,
        newly_discovered_ads=row.newly_discovered_ads,
        creative_groups=row.creative_groups,
        exact_duplicate_ads=row.exact_duplicate_ads,
        near_duplicate_ads=row.near_duplicate_ads,
        fanpage_related_ads=row.fanpage_related_ads,
        domain_related_ads=row.domain_related_ads,
        distinct_fanpages=row.distinct_fanpages,
        ads_with_start_date_count=0,
        min_observed_at=row.min_observed_at,
        latest_confirmed_at=row.max_confirmed_at,
        snapshot_present=True,
    )


def _row_to_summary_metrics(row: DailyGrowthMetricRow) -> GrowthSummaryMetrics:
    return GrowthSummaryMetrics(
        observed_ads=row.observed_ads,
        active_ads=row.active_ads,
        stopped_ads=row.stopped_ads,
        unknown_status_ads=row.unknown_status_ads,
        newly_launched_ads=row.newly_launched_ads,
        newly_discovered_ads=row.newly_discovered_ads,
        creative_groups=row.creative_groups,
        exact_duplicate_ads=row.exact_duplicate_ads,
        near_duplicate_ads=row.near_duplicate_ads,
        fanpage_related_ads=row.fanpage_related_ads,
        domain_related_ads=row.domain_related_ads,
        distinct_fanpages=row.distinct_fanpages,
        ads_with_start_date_count=0,
    )


def _to_summary_metrics(row: WindowGrowthSummaryRow) -> GrowthSummaryMetrics:
    return GrowthSummaryMetrics(
        observed_ads=row.observed_ads,
        active_ads=row.active_ads,
        stopped_ads=row.stopped_ads,
        unknown_status_ads=row.unknown_status_ads,
        newly_launched_ads=row.newly_launched_ads,
        newly_discovered_ads=row.newly_discovered_ads,
        creative_groups=row.creative_groups,
        exact_duplicate_ads=row.exact_duplicate_ads,
        near_duplicate_ads=row.near_duplicate_ads,
        fanpage_related_ads=row.fanpage_related_ads,
        domain_related_ads=row.domain_related_ads,
        distinct_fanpages=row.distinct_fanpages,
        ads_with_start_date_count=row.ads_with_start_date_count,
    )


def _zero_summary_row() -> WindowGrowthSummaryRow:
    return WindowGrowthSummaryRow(
        observed_ads=0,
        active_ads=0,
        stopped_ads=0,
        unknown_status_ads=0,
        newly_launched_ads=0,
        newly_discovered_ads=0,
        creative_groups=0,
        exact_duplicate_ads=0,
        near_duplicate_ads=0,
        fanpage_related_ads=0,
        domain_related_ads=0,
        ads_with_start_date_count=0,
        distinct_fanpages=0,
        observed_snapshot_days=0,
        min_observed_at=None,
        max_confirmed_at=None,
    )


def _encode_snapshot_cursor(*, ad_id: UUID, observed_at: datetime, row_id: UUID) -> str:
    payload = _SnapshotCursorPayload(
        v=1, ad_id=ad_id, observed_at=observed_at.astimezone(UTC), id=row_id
    )
    raw = payload.model_dump_json().encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"history.v1.{encoded}"


def _decode_snapshot_cursor(
    cursor: str, *, expected_ad_id: UUID | None
) -> _SnapshotCursorPayload:
    if not isinstance(cursor, str) or not cursor.startswith("history.v1."):
        raise InvalidHistoryQueryError()
    token = cursor[len("history.v1.") :]
    if not token:
        raise InvalidHistoryQueryError()
    padded = token + ("=" * ((4 - len(token) % 4) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data: Any = json.loads(raw.decode("utf-8"))
        parsed = _SnapshotCursorPayload.model_validate(data)
    except (ValueError, TypeError, UnicodeDecodeError):
        raise InvalidHistoryQueryError() from None
    if parsed.v != 1:
        raise InvalidHistoryQueryError()
    if expected_ad_id is not None and parsed.ad_id != expected_ad_id:
        raise InvalidHistoryQueryError()
    return parsed
