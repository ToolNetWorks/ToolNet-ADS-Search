"""Demand-driven ADS synchronization service with budget, deadline, and idempotency."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from uuid import UUID, uuid4
from weakref import WeakKeyDictionary

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import (
    ConfigurationError,
    DatabaseError,
    InsufficientCreditsError,
    LiveRequestsDisabledError,
    PermissionDeniedError,
    RateLimitError,
    ToolNetError,
)
from backend.app.core.logging import get_logger
from backend.app.db.session import session_transaction
from backend.app.models import CollectorJob
from backend.app.providers.gateway.schemas import CacheState
from backend.app.repositories.ingestion import CollectorJobRepository
from backend.app.schemas.search import Cursor, SearchMode, SearchQuery
from backend.app.services.collector.exceptions import (
    CollectorDisabledError,
    CollectorError,
    CollectorInputError,
    CollectorTimeoutError,
    DuplicateCollectorJobError,
    JobLeaseLostError,
    SyncDeadlineExceededError,
    SyncDisabledError,
)
from backend.app.services.collector.ingestion import BatchIngestionCoordinator
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.collector.provenance import (
    build_job_idempotency_key,
    build_query_fingerprint,
    utc_now,
)
from backend.app.services.collector.schemas import (
    BatchResult,
    CollectorJobStatus,
    IngestionCounts,
    SkippedRecord,
)
from backend.app.services.search.local_schemas import UpstreamAccessContext
from backend.app.services.search.pagination import query_fingerprint as search_query_fp
from backend.app.services.search.schemas import (
    AdDetailsQuery,
    PageAdsQuery,
    PaginationState,
    SearchAd,
    SearchResponse,
)
from backend.app.services.search.service import SearchService

logger = get_logger(__name__)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]
SyncOperation = Literal[
    "sync_keyword",
    "sync_fanpage",
    "refresh_known",
    "continue_cursor",
]


class SyncRequest(BaseModel):
    """Explicit demand-driven synchronization request with budget and deadline."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    operation: SyncOperation
    provider: str = Field(
        default="toolzerhub",
        pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$",
    )
    platform: str = Field(default="meta", min_length=1, max_length=32)
    country: str = Field(default="VN", pattern=r"^(?:[A-Z]{2}|ALL)$")
    keyword: str | None = Field(default=None, min_length=1, max_length=250)
    mode: SearchMode = "keyword"
    exact_match: bool = False
    active_status: Literal["all", "active", "inactive"] = "active"
    media_type: Literal["all", "image", "video"] = "all"
    page_id: str | None = Field(default=None, pattern=r"^[0-9]{1,64}$")
    known_library_ids: list[str] = Field(default_factory=list, max_length=25)
    pagination_state: PaginationState | None = None
    page_size: int = Field(default=10, ge=1, le=100)
    page_budget: int = Field(default=1, ge=1, le=3)
    timeout_seconds: float | None = Field(
        default=None, gt=0, le=300, allow_inf_nan=False
    )
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)
    upstream_access: UpstreamAccessContext = Field(
        default_factory=UpstreamAccessContext
    )
    is_automatic: bool = False
    worker_id: str | None = Field(default=None, min_length=1, max_length=128)
    queued_job_id: UUID | None = None
    claimed_heartbeat_at: datetime | None = None

    @model_validator(mode="after")
    def validate_operation_inputs(self) -> SyncRequest:
        if self.operation == "sync_keyword" and self.keyword is None:
            raise ValueError("sync_keyword requires a non-empty keyword.")
        if self.operation == "sync_fanpage" and self.page_id is None:
            raise ValueError("sync_fanpage requires a valid page_id.")
        if self.operation == "continue_cursor":
            if self.pagination_state is None or self.pagination_state.next_cursor is None:
                raise ValueError(
                    "continue_cursor requires pagination_state with next_cursor."
                )
            if self.keyword is None and self.page_id is None:
                raise ValueError(
                    "continue_cursor requires either keyword or page_id context."
                )
        if self.operation == "refresh_known":
            if not self.known_library_ids:
                raise ValueError("refresh_known requires at least one library_id.")
            if self.keyword is None and self.page_id is None:
                raise ValueError(
                    "refresh_known requires a keyword or page_id scope."
                )
        return self


class SyncResult(BaseModel):
    """Synchronization outcome including job metadata, cursor, and counts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: UUID
    idempotency_key: str
    query_fingerprint: str | None = None
    provider: str
    operation: SyncOperation
    cursor_context: Cursor | None = None
    next_cursor: Cursor | None = None
    has_more: bool = False
    page_budget: int = Field(ge=0)
    deadline_at: datetime | None = None
    status: CollectorJobStatus
    started_at: datetime
    completed_at: datetime
    counts: IngestionCounts
    skipped_records: list[SkippedRecord] = Field(default_factory=list)
    idempotent_replay: bool = False
    gateway_requests_made: int = Field(default=0, ge=0)
    cache_state: CacheState | None = None
    error_code: str | None = None


class AdsSynchronizationService:
    """Coordinate explicit, bounded upstream synchronization via SearchService + Mode A."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        search_service: SearchService | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        coordinator: BatchIngestionCoordinator | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.search_service = search_service
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self.coordinator = coordinator or BatchIngestionCoordinator()
        self._clock = clock or utc_now
        self._semaphores: WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Semaphore
        ] = WeakKeyDictionary()

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        semaphore = self._semaphores.get(loop)
        if semaphore is None:
            semaphore = asyncio.Semaphore(self.settings.collector_max_concurrent_jobs)
            self._semaphores[loop] = semaphore
        return semaphore

    async def synchronize(self, request: SyncRequest) -> SyncResult:
        """Execute one bounded synchronization job without holding DB locks across HTTP."""

        self._enforce_preflight_guards(request)
        search_service = self._require_search_service()

        country_hint = None if request.country == "ALL" else request.country
        policy = self.policy_registry.require_storable(
            request.provider, country_code=country_hint
        )

        search_op, op_query, q_fp = self._build_search_operation_query(
            request, search_service
        )
        timeout_seconds = request.timeout_seconds or self.settings.collector_job_timeout
        started_at = self._clock().astimezone(UTC)
        deadline_at = started_at + timedelta(seconds=timeout_seconds)
        cursor_context = _resolve_input_cursor(request)
        job_key = request.idempotency_key or build_job_idempotency_key(
            provider=request.provider,
            operation=request.operation,
            query_fingerprint_hex=q_fp,
            cursor=cursor_context,
            payload_digest=uuid4().hex if request.operation == "refresh_known" else None,
        )

        async with self._semaphore():
            return await self._run_sync_job(
                request=request,
                search_service=search_service,
                search_op=search_op,
                op_query=op_query,
                policy=policy,
                query_fingerprint=q_fp,
                cursor_context=cursor_context,
                job_key=job_key,
                started_at=started_at,
                deadline_at=deadline_at,
                timeout_seconds=timeout_seconds,
                country_hint=country_hint,
            )

    def _enforce_preflight_guards(self, request: SyncRequest) -> None:
        if not self.settings.ads_sync_enabled:
            raise SyncDisabledError()
        if request.is_automatic and not self.settings.ads_sync_auto_enabled:
            raise SyncDisabledError()
        if not self.settings.collector_enabled:
            raise CollectorDisabledError()
        if not self.settings.ads_live_requests_enabled:
            raise LiveRequestsDisabledError()
        if not request.upstream_access.authorized:
            raise PermissionDeniedError()
        if request.upstream_access.remaining_customer_budget < request.page_budget:
            raise InsufficientCreditsError()
        if not request.upstream_access.provider_quota_available:
            raise RateLimitError()

        allowed_budget = min(
            self.settings.local_search_max_upstream_pages,
            self.settings.collector_max_pages_per_job,
            self.settings.ads_max_requests_per_job,
        )
        if request.page_budget > allowed_budget:
            raise CollectorInputError()

    def _require_search_service(self) -> SearchService:
        if self.search_service is None:
            raise ConfigurationError()
        return self.search_service

    def _build_search_operation_query(
        self, request: SyncRequest, search_service: SearchService
    ) -> tuple[str, SearchQuery | PageAdsQuery | AdDetailsQuery, str]:
        if (
            request.operation == "refresh_known"
            and len(request.known_library_ids) == 1
            and request.page_id is not None
            and request.keyword is None
        ):
            detail_query = AdDetailsQuery(
                provider=request.provider,
                country=request.country,
                library_id=request.known_library_ids[0],
                page_id=request.page_id,
            )
            search_service.filters.validate(detail_query, "details")
            fp = build_query_fingerprint(
                SearchQuery(
                    provider=request.provider,
                    country=request.country,
                    keyword=request.known_library_ids[0],
                )
            )
            return "details", detail_query, fp

        if request.operation == "sync_fanpage" or (
            request.keyword is None and request.page_id is not None
        ):
            assert request.page_id is not None
            page_query = PageAdsQuery(
                provider=request.provider,
                country=request.country,
                page_id=request.page_id,
                active_status=request.active_status,
                media_type=request.media_type,
                page_size=request.page_size,
                cursor=(
                    request.pagination_state.next_cursor
                    if request.pagination_state is not None
                    else None
                ),
            )
            search_service.filters.validate(page_query, "page")
            return "page", page_query, search_query_fp(page_query)

        assert request.keyword is not None
        search_query = SearchQuery(
            provider=request.provider,
            country=request.country,
            keyword=request.keyword,
            mode=request.mode,
            exact_match=request.exact_match,
            active_status=request.active_status,
            media_type=request.media_type,
            page_size=request.page_size,
            cursor=(
                request.pagination_state.next_cursor
                if request.pagination_state is not None
                else None
            ),
        )
        search_service.filters.validate(search_query, "search")
        return "search", search_query, search_query_fp(search_query)

    async def _run_sync_job(
        self,
        *,
        request: SyncRequest,
        search_service: SearchService,
        search_op: str,
        op_query: SearchQuery | PageAdsQuery | AdDetailsQuery,
        policy: SourceStoragePolicy,
        query_fingerprint: str,
        cursor_context: str | None,
        job_key: str,
        started_at: datetime,
        deadline_at: datetime,
        timeout_seconds: float,
        country_hint: str | None,
    ) -> SyncResult:
        worker_owner = request.worker_id or f"sync:{uuid4().hex[:12]}"
        job, replay = await self._claim_or_start_job(
            request=request,
            job_key=job_key,
            query_fingerprint=query_fingerprint,
            cursor_context=cursor_context,
            started_at=started_at,
            deadline_at=deadline_at,
            lease_seconds=timeout_seconds,
            worker_owner=worker_owner,
        )
        if replay is not None:
            return replay

        gateway_requests_made = 0
        responses: list[SearchResponse] = []
        raw_ads_to_ingest: list[SearchAd] = []
        next_cursor: Cursor | None = None
        has_more = False
        cache_state: CacheState | None = None

        try:
            async with asyncio.timeout(timeout_seconds) as timeout_cm:
                try:
                    remaining_before_http = (
                        deadline_at - self._clock().astimezone(UTC)
                    ).total_seconds()
                    if remaining_before_http <= 0:
                        raise SyncDeadlineExceededError()

                    if search_op == "details":
                        assert isinstance(op_query, AdDetailsQuery)
                        detail_resp = await search_service.get_ad_details(op_query)
                        gateway_requests_made = 1
                        cache_state = detail_resp.cache
                        raw_ads_to_ingest = [
                            SearchAd.model_validate(detail_resp.data.model_dump())
                        ]
                    else:
                        first_resp = await self._execute_page_call(
                            request=request,
                            search_service=search_service,
                            search_op=search_op,
                            op_query=op_query,
                        )
                        gateway_requests_made += 1
                        responses.append(first_resp)
                        current = first_resp
                        while (
                            gateway_requests_made < request.page_budget
                            and current.data.has_next_page
                            and current.data.pagination.next_cursor is not None
                        ):
                            assert isinstance(op_query, (SearchQuery, PageAdsQuery))
                            current = await search_service.next_page(
                                op_query, current.data.pagination
                            )
                            gateway_requests_made += 1
                            responses.append(current)

                        cache_state = responses[0].cache if responses else None
                        raw_ads_to_ingest = [
                            ad for resp in responses for ad in resp.data.items
                        ]
                        if responses:
                            next_cursor = responses[-1].data.pagination.next_cursor
                            has_more = responses[-1].data.has_next_page
                except asyncio.CancelledError:
                    if timeout_cm.expired():
                        raise
                    await self._finalize_failure_safely(
                        job.id, status="cancelled", error_code="COLLECTOR_CANCELLED"
                    )
                    raise
                except ToolNetError as exc:
                    await self._finalize_failure_safely(
                        job.id, status="failed", error_code=exc.code
                    )
                    raise
                except (httpx.HTTPError, ValueError, TypeError, RuntimeError, OSError):
                    await self._finalize_failure_safely(
                        job.id, status="failed", error_code="COLLECTOR_ERROR"
                    )
                    raise CollectorError() from None

                if request.operation == "refresh_known":
                    wanted = set(request.known_library_ids)
                    raw_ads_to_ingest = [
                        ad for ad in raw_ads_to_ingest if ad.library_id in wanted
                    ]

                return await self._persist_sync_records(
                    job=job,
                    worker_owner=worker_owner,
                    request=request,
                    raw_ads=raw_ads_to_ingest,
                    policy=policy,
                    query_fingerprint=query_fingerprint,
                    country_hint=country_hint,
                    cache_state=cache_state,
                    gateway_requests_made=gateway_requests_made,
                    cursor_context=cursor_context,
                    next_cursor=next_cursor,
                    has_more=has_more,
                    timeout_cm=timeout_cm,
                )
        except TimeoutError:
            await self._finalize_failure_safely(
                job.id, status="failed", error_code="COLLECTOR_TIMEOUT"
            )
            raise CollectorTimeoutError() from None

    async def _claim_or_start_job(
        self,
        *,
        request: SyncRequest,
        job_key: str,
        query_fingerprint: str,
        cursor_context: str | None,
        started_at: datetime,
        deadline_at: datetime,
        lease_seconds: float,
        worker_owner: str,
    ) -> tuple[CollectorJob, SyncResult | None]:
        lease_expires_at = started_at + timedelta(seconds=lease_seconds)
        try:
            async with self._session_factory() as session:
                repo = CollectorJobRepository(session)
                if request.queued_job_id is not None:
                    if request.claimed_heartbeat_at is not None:
                        claimed_job = await repo.consume_claimed_job(
                            request.queued_job_id,
                            worker_id=worker_owner,
                            expected_heartbeat_at=request.claimed_heartbeat_at,
                            started_at=started_at,
                            lease_expires_at=lease_expires_at,
                            deadline_at=deadline_at,
                        )
                    else:
                        claimed_job = await repo.claim_queued_by_id(
                            request.queued_job_id,
                            worker_id=worker_owner,
                            started_at=started_at,
                            lease_expires_at=lease_expires_at,
                        )
                    if claimed_job is not None:
                        return claimed_job, None
                    existing = await repo.get_by_id(request.queued_job_id)
                    if existing is None:
                        raise CollectorInputError()
                    job, created = existing, False
                else:
                    job, created = await repo.claim_or_get(
                        provider=request.provider,
                        operation=request.operation,
                        idempotency_key=job_key,
                        query_fingerprint=query_fingerprint,
                        started_at=started_at,
                        worker_id=worker_owner,
                        lease_expires_at=lease_expires_at,
                        deadline_at=deadline_at,
                        cursor_context=cursor_context,
                        page_budget=request.page_budget,
                    )
        except SQLAlchemyError:
            raise DatabaseError() from None

        if created:
            return job, None

        if job.status in {"succeeded", "partial"} and job.completed_at is not None:
            return job, SyncResult(
                job_id=job.id,
                idempotency_key=job.idempotency_key,
                query_fingerprint=job.query_fingerprint,
                provider=job.provider,
                operation=request.operation,
                cursor_context=job.cursor_context,
                next_cursor=job.cursor_context,
                has_more=False,
                page_budget=job.page_budget,
                deadline_at=job.deadline_at,
                status=cast(CollectorJobStatus, job.status),
                started_at=job.started_at,
                completed_at=job.completed_at,
                counts=IngestionCounts(
                    records_received=job.records_received,
                    records_inserted=job.records_inserted,
                    records_updated=job.records_updated,
                    records_skipped=job.records_skipped,
                ),
                idempotent_replay=True,
                gateway_requests_made=0,
                error_code=job.error_code,
            )

        raise DuplicateCollectorJobError()

    async def _execute_page_call(
        self,
        *,
        request: SyncRequest,
        search_service: SearchService,
        search_op: str,
        op_query: SearchQuery | PageAdsQuery | AdDetailsQuery,
    ) -> SearchResponse:
        if request.operation == "continue_cursor" and request.pagination_state is not None:
            assert isinstance(op_query, (SearchQuery, PageAdsQuery))
            return await search_service.next_page(op_query, request.pagination_state)
        if search_op == "page":
            assert isinstance(op_query, PageAdsQuery)
            return await search_service.get_page_ads(op_query)
        assert isinstance(op_query, SearchQuery)
        return await search_service.search(op_query)

    async def _persist_sync_records(
        self,
        *,
        job: CollectorJob,
        worker_owner: str,
        request: SyncRequest,
        raw_ads: list[SearchAd],
        policy: SourceStoragePolicy,
        query_fingerprint: str,
        country_hint: str | None,
        cache_state: CacheState | None,
        gateway_requests_made: int,
        cursor_context: str | None,
        next_cursor: Cursor | None,
        has_more: bool,
        timeout_cm: asyncio.Timeout,
    ) -> SyncResult:
        received_at = self._clock().astimezone(UTC)
        completed_at = max(received_at, job.started_at)
        try:
            async with self._session_factory() as session:
                job_repo = CollectorJobRepository(session)
                renewed = await job_repo.renew_lease(
                    job.id,
                    worker_id=worker_owner,
                    heartbeat_at=received_at,
                    lease_expires_at=received_at + timedelta(seconds=60),
                )
                if renewed is None:
                    raise JobLeaseLostError()

                batch_result: BatchResult = await self.coordinator.ingest_batch(
                    session,
                    job_id=job.id,
                    raw_records=raw_ads,
                    provider=request.provider,
                    platform=request.platform.strip().casefold(),
                    operation=request.operation,
                    policy=policy,
                    query_fingerprint=query_fingerprint,
                    default_country_code=country_hint,
                    cache_state=cache_state,
                    response_received_at=received_at,
                    source_observed_at=None,
                    batch_index=0,
                    start_index=0,
                )
                final_status: CollectorJobStatus = (
                    "partial" if batch_result.status == "partial" else "succeeded"
                )
                await job_repo.finalize(
                    job.id,
                    status=final_status,
                    completed_at=completed_at,
                    records_received=batch_result.counts.records_received,
                    records_inserted=batch_result.counts.records_inserted,
                    records_updated=batch_result.counts.records_updated,
                    records_skipped=batch_result.counts.records_skipped,
                    error_code=None,
                    cursor_context=next_cursor or cursor_context,
                )
        except asyncio.CancelledError:
            if timeout_cm.expired():
                raise
            await self._finalize_failure_safely(
                job.id, status="cancelled", error_code="COLLECTOR_CANCELLED"
            )
            raise
        except ToolNetError as exc:
            await self._finalize_failure_safely(
                job.id, status="failed", error_code=exc.code
            )
            raise
        except SQLAlchemyError:
            await self._finalize_failure_safely(
                job.id, status="failed", error_code=DatabaseError.code
            )
            raise DatabaseError() from None

        logger.info(
            "ads_sync_job_completed",
            job_id=str(job.id),
            provider=request.provider,
            operation=request.operation,
            status=final_status,
            gateway_requests=gateway_requests_made,
            inserted=batch_result.counts.records_inserted,
            updated=batch_result.counts.records_updated,
        )
        return SyncResult(
            job_id=job.id,
            idempotency_key=job.idempotency_key,
            query_fingerprint=query_fingerprint,
            provider=request.provider,
            operation=request.operation,
            cursor_context=cursor_context,
            next_cursor=next_cursor,
            has_more=has_more,
            page_budget=request.page_budget,
            deadline_at=job.deadline_at,
            status=final_status,
            started_at=job.started_at,
            completed_at=completed_at,
            counts=batch_result.counts,
            skipped_records=batch_result.skipped_records,
            idempotent_replay=batch_result.idempotent_replay,
            gateway_requests_made=gateway_requests_made,
            cache_state=cache_state,
            error_code=None,
        )

    async def _finalize_failure_safely(
        self, job_id: UUID, *, status: str, error_code: str
    ) -> None:
        async def _write() -> None:
            async with self._session_factory() as session:
                await CollectorJobRepository(session).finalize(
                    job_id,
                    status=status,
                    completed_at=self._clock().astimezone(UTC),
                    records_received=0,
                    records_inserted=0,
                    records_updated=0,
                    records_skipped=0,
                    error_code=error_code,
                )

        try:
            await asyncio.shield(asyncio.wait_for(_write(), timeout=2.0))
        except (SQLAlchemyError, TimeoutError, OSError, asyncio.CancelledError):
            logger.warning(
                "ads_sync_finalize_failed",
                job_id=str(job_id),
                status=status,
                error_code=error_code,
            )


def _resolve_input_cursor(request: SyncRequest) -> str | None:
    if request.pagination_state is not None:
        return request.pagination_state.next_cursor
    return None
