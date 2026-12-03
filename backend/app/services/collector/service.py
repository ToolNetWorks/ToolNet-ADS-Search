from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4
from weakref import WeakKeyDictionary

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import (
    DatabaseError,
    LiveRequestsDisabledError,
    ToolNetError,
)
from backend.app.core.logging import get_logger
from backend.app.db.session import session_transaction, single_statement_read
from backend.app.models import CollectorJob
from backend.app.providers.gateway import GatewayClient, GatewayResponseError
from backend.app.providers.gateway.schemas import CacheState
from backend.app.repositories.ingestion import CollectorJobRepository
from backend.app.schemas.ads import NormalizedAd
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.collector.exceptions import (
    CollectorDisabledError,
    CollectorError,
    CollectorInputError,
    CollectorTimeoutError,
    DuplicateCollectorJobError,
)
from backend.app.services.collector.ingestion import BatchIngestionCoordinator
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.collector.provenance import (
    build_query_fingerprint,
    utc_now,
)
from backend.app.services.collector.schemas import (
    BatchResult,
    CollectionRequest,
    CollectionResult,
    CollectorJobStatus,
    IngestAdsRequest,
    IngestionCounts,
    IngestSearchRequest,
    SkippedRecord,
)
from backend.app.services.search.schemas import SearchResponse
from backend.app.services.search.service import SearchService

logger = get_logger(__name__)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class CollectorService:
    """Demand-driven ADS collector supporting offline ingestion and Gateway collection."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        search_service: SearchService | None = None,
        policy_registry: SourcePolicyRegistry | None = None,
        session_factory: SessionFactory | None = None,
        coordinator: BatchIngestionCoordinator | None = None,
        benchmarks: BenchmarkRegistry | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.search_service = search_service
        self.policy_registry = policy_registry or SourcePolicyRegistry()
        self._session_factory: SessionFactory = session_factory or session_transaction
        self._read_session_factory = session_factory or single_statement_read
        self.coordinator = coordinator or BatchIngestionCoordinator(policy_registry=self.policy_registry, benchmarks=benchmarks)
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

    async def collect_query(self, request: CollectionRequest) -> CollectionResult:
        """Mode B: collect one query page via Gateway when permitted and persist it."""

        if not self.settings.collector_enabled:
            raise CollectorDisabledError()

        allowed_pages = min(
            self.settings.collector_max_pages_per_job,
            self.settings.ads_max_requests_per_job,
        )
        if request.max_pages > allowed_pages:
            raise CollectorInputError()

        batch_size = self._resolve_batch_size(request.batch_size)
        search_service = self._require_permitted_search_service()
        search_service.filters.validate(request.query, "search")

        country_hint = (
            None if request.query.country == "ALL" else request.query.country
        )
        policy = self.policy_registry.require_storable(
            request.query.provider, country_code=country_hint
        )

        q_fp = build_query_fingerprint(request.query)
        job_key = request.idempotency_key or (
            f"{request.query.provider}:search:{q_fp[:24]}:{uuid4().hex}"
        )

        async with self._semaphore():
            return await self._run_collect_query(
                request=request,
                search_service=search_service,
                policy=policy,
                query_fingerprint=q_fp,
                job_key=job_key,
                batch_size=batch_size,
                country_hint=country_hint,
            )

    async def ingest_search_response(
        self, request: IngestSearchRequest
    ) -> CollectionResult:
        """Mode A: ingest existing SearchResponse without calling the Gateway."""

        if not self.settings.collector_enabled:
            raise CollectorDisabledError()

        batch_size = self._resolve_batch_size(request.batch_size)
        provider = (
            request.response.provider or request.response.data.provider
        ).strip().casefold()
        country_hint = (
            request.query.country
            if request.query is not None and request.query.country != "ALL"
            else None
        )
        policy = self.policy_registry.require_storable(
            provider, country_code=country_hint
        )
        q_fp = request.response.data.pagination.query_fingerprint
        received_at = request.response_received_at or utc_now()
        job_key = (
            request.idempotency_key
            or f"{provider}:{request.operation}:{uuid4().hex}"
        )

        async def ingest(key: str) -> CollectionResult:
            return await self._run_ingest_records(
                raw_records=request.response.data.items,
                provider=provider,
                platform=request.platform,
                operation=request.operation,
                policy=policy,
                query_fingerprint=q_fp,
                default_country_code=country_hint,
                cache_state=request.response.cache,
                response_received_at=received_at,
                source_observed_at=request.source_observed_at,
                job_key=key,
                batch_size=batch_size,
                on_duplicate=request.on_duplicate,
                gateway_requests_made=0,
            )

        async with self._semaphore():
            if request.operation != "local_first_search" or request.response.cache not in {"hit", "stale"}:
                return await ingest(job_key)
            items = request.response.data.items
            if not items:
                return await ingest(job_key)
            # Only an attested observation can be shared by separate submissions.
            material = [provider, request.platform, country_hint, q_fp, policy.model_dump(mode="json"),
                        [ad.model_dump(mode="json", exclude_none=True) for ad in items]]
            content = hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()
            retry_key = hashlib.sha256(f"{job_key}:{content}".encode()).hexdigest()
            if request.on_duplicate != "return_existing" or not all(ad.observed_at for ad in items):
                return await ingest(retry_key)
            try:
                result = await ingest(f"search-cache:{content}")
            except DuplicateCollectorJobError:
                # A pending or failed job cannot certify that these records were stored.
                return await ingest(retry_key)
            if result.idempotent_replay and result.status == "partial":
                return await ingest(retry_key)
            return result

    async def ingest_ads(self, request: IngestAdsRequest) -> CollectionResult:
        """Mode A: ingest ad records directly without generating Gateway requests."""

        if not self.settings.collector_enabled:
            raise CollectorDisabledError()

        batch_size = self._resolve_batch_size(request.batch_size)
        provider = request.provider.strip().casefold()
        policy = self.policy_registry.require_storable(
            provider, country_code=request.country_code
        )
        received_at = request.response_received_at or utc_now()
        job_key = (
            request.idempotency_key
            or f"{provider}:{request.operation}:{uuid4().hex}"
        )

        async with self._semaphore():
            return await self._run_ingest_records(
                raw_records=request.ads,
                provider=provider,
                platform=request.platform,
                operation=request.operation,
                policy=policy,
                query_fingerprint=request.query_fingerprint,
                default_country_code=request.country_code,
                cache_state=request.cache_state,
                response_received_at=received_at,
                source_observed_at=request.source_observed_at,
                job_key=job_key,
                batch_size=batch_size,
                on_duplicate=request.on_duplicate,
                gateway_requests_made=0,
            )

    async def _run_collect_query(
        self,
        *,
        request: CollectionRequest,
        search_service: SearchService,
        policy: SourceStoragePolicy,
        query_fingerprint: str,
        job_key: str,
        batch_size: int,
        country_hint: str | None,
    ) -> CollectionResult:
        started_at = utc_now()
        job, existing_result = await self._claim_job(
            provider=request.query.provider,
            operation="search",
            idempotency_key=job_key,
            query_fingerprint=query_fingerprint,
            started_at=started_at,
            on_duplicate=request.on_duplicate,
        )
        if existing_result is not None:
            return existing_result

        responses: list[SearchResponse] = []
        gateway_requests_made = 0
        try:
            async with asyncio.timeout(
                self.settings.collector_job_timeout
            ) as timeout_cm:
                try:
                    # Never hold a database transaction or row lock while waiting for HTTP.
                    page_response = await search_service.search(request.query)
                    gateway_requests_made += 1
                    responses.append(page_response)

                    current = page_response
                    while (
                        gateway_requests_made < request.max_pages
                        and current.data.has_next_page
                        and current.data.pagination.next_cursor is not None
                    ):
                        current = await search_service.next_page(
                            request.query, current.data.pagination
                        )
                        gateway_requests_made += 1
                        responses.append(current)

                    for resp in responses:
                        resp_provider = (
                            resp.provider or resp.data.provider
                        ).strip().casefold()
                        if resp_provider != request.query.provider:
                            raise GatewayResponseError()
                except asyncio.CancelledError:
                    if timeout_cm.expired():
                        raise
                    await self._finalize_failure_safely(
                        job.id,
                        status="cancelled",
                        error_code="COLLECTOR_CANCELLED",
                        counts=IngestionCounts(),
                    )
                    raise
                except ToolNetError as exc:
                    await self._finalize_failure_safely(
                        job.id,
                        status="failed",
                        error_code=exc.code,
                        counts=IngestionCounts(),
                    )
                    raise
                except (httpx.HTTPError, ValueError, TypeError, RuntimeError, OSError):
                    await self._finalize_failure_safely(
                        job.id,
                        status="failed",
                        error_code="COLLECTOR_ERROR",
                        counts=IngestionCounts(),
                    )
                    raise CollectorError() from None

                response_received_at = utc_now()
                combined_items = [
                    item for resp in responses for item in resp.data.items
                ]
                cache_state = responses[0].cache if responses else None
                return await self._persist_claimed_job_records(
                    job=job,
                    raw_records=combined_items,
                    provider=request.query.provider,
                    platform=request.platform,
                    operation="search",
                    policy=policy,
                    query_fingerprint=query_fingerprint,
                    default_country_code=country_hint,
                    cache_state=cache_state,
                    response_received_at=response_received_at,
                    source_observed_at=None,
                    batch_size=batch_size,
                    gateway_requests_made=gateway_requests_made,
                    timeout_cm=timeout_cm,
                )
        except TimeoutError:
            await self._finalize_failure_safely(
                job.id,
                status="failed",
                error_code="COLLECTOR_TIMEOUT",
                counts=IngestionCounts(),
            )
            raise CollectorTimeoutError() from None

    async def _run_ingest_records(
        self,
        *,
        raw_records: Sequence[NormalizedAd | dict[str, Any]],
        provider: str,
        platform: str,
        operation: str,
        policy: SourceStoragePolicy,
        query_fingerprint: str | None,
        default_country_code: str | None,
        cache_state: CacheState | None,
        response_received_at: datetime,
        source_observed_at: datetime | None,
        job_key: str,
        batch_size: int,
        on_duplicate: str,
        gateway_requests_made: int,
    ) -> CollectionResult:
        job, existing_result = await self._claim_job(
            provider=provider,
            operation=operation,
            idempotency_key=job_key,
            query_fingerprint=query_fingerprint,
            started_at=utc_now(),
            on_duplicate=on_duplicate,
        )
        if existing_result is not None:
            return existing_result

        return await self._persist_claimed_job_records_with_timeout(
            job=job,
            raw_records=raw_records,
            provider=provider,
            platform=platform,
            operation=operation,
            policy=policy,
            query_fingerprint=query_fingerprint,
            default_country_code=default_country_code,
            cache_state=cache_state,
            response_received_at=response_received_at,
            source_observed_at=source_observed_at,
            batch_size=batch_size,
            gateway_requests_made=gateway_requests_made,
        )

    async def _persist_claimed_job_records_with_timeout(
        self,
        *,
        job: CollectorJob,
        raw_records: Sequence[NormalizedAd | dict[str, Any]],
        provider: str,
        platform: str,
        operation: str,
        policy: SourceStoragePolicy,
        query_fingerprint: str | None,
        default_country_code: str | None,
        cache_state: CacheState | None,
        response_received_at: datetime,
        source_observed_at: datetime | None,
        batch_size: int,
        gateway_requests_made: int,
    ) -> CollectionResult:
        try:
            async with asyncio.timeout(
                self.settings.collector_job_timeout
            ) as timeout_cm:
                return await self._persist_claimed_job_records(
                    job=job,
                    raw_records=raw_records,
                    provider=provider,
                    platform=platform,
                    operation=operation,
                    policy=policy,
                    query_fingerprint=query_fingerprint,
                    default_country_code=default_country_code,
                    cache_state=cache_state,
                    response_received_at=response_received_at,
                    source_observed_at=source_observed_at,
                    batch_size=batch_size,
                    gateway_requests_made=gateway_requests_made,
                    timeout_cm=timeout_cm,
                )
        except TimeoutError:
            await self._finalize_failure_safely(
                job.id,
                status="failed",
                error_code="COLLECTOR_TIMEOUT",
                counts=IngestionCounts(),
            )
            raise CollectorTimeoutError() from None

    async def _claim_job(
        self,
        *,
        provider: str,
        operation: str,
        idempotency_key: str,
        query_fingerprint: str | None,
        started_at: datetime,
        on_duplicate: str,
    ) -> tuple[CollectorJob, CollectionResult | None]:
        try:
            job = None
            created = False
            if idempotency_key.startswith("search-cache:") and on_duplicate == "return_existing":
                async with self._read_session_factory() as session:
                    job = await CollectorJobRepository(session).get_by_idempotency_key(idempotency_key)
            if job is None:
                async with self._session_factory() as session:
                    job, created = await CollectorJobRepository(session).claim_or_get(
                        provider=provider, operation=operation, idempotency_key=idempotency_key,
                        query_fingerprint=query_fingerprint, started_at=started_at,
                    )
        except SQLAlchemyError:
            raise DatabaseError() from None

        if created:
            return job, None

        if (
            on_duplicate == "return_existing"
            and job.status in {"succeeded", "partial"}
            and job.completed_at is not None
        ):
            return job, CollectionResult(
                job_id=job.id,
                idempotency_key=job.idempotency_key,
                provider=job.provider,
                operation=job.operation,
                query_fingerprint=job.query_fingerprint,
                status=job.status,  # type: ignore[arg-type]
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

    async def _persist_claimed_job_records(
        self,
        *,
        job: CollectorJob,
        raw_records: Sequence[NormalizedAd | dict[str, Any]],
        provider: str,
        platform: str,
        operation: str,
        policy: SourceStoragePolicy,
        query_fingerprint: str | None,
        default_country_code: str | None,
        cache_state: CacheState | None,
        response_received_at: datetime,
        source_observed_at: datetime | None,
        batch_size: int,
        gateway_requests_made: int,
        timeout_cm: asyncio.Timeout | None = None,
    ) -> CollectionResult:
        slices = (
            [
                (idx, start, raw_records[start : start + batch_size])
                for idx, start in enumerate(range(0, len(raw_records), batch_size))
            ]
            if raw_records
            else [(0, 0, [])]
        )

        batch_results: list[BatchResult] = []
        completed_at = utc_now()
        try:
            for batch_index, start_index, chunk in slices:
                is_final_slice = batch_index == len(slices) - 1
                async with self._session_factory() as session:
                    batch_result = await self.coordinator.ingest_batch(
                        session,
                        job_id=job.id,
                        raw_records=chunk,
                        provider=provider,
                        platform=platform,
                        operation=operation,
                        policy=policy,
                        query_fingerprint=query_fingerprint,
                        default_country_code=default_country_code,
                        cache_state=cache_state,
                        response_received_at=response_received_at,
                        source_observed_at=source_observed_at,
                        batch_index=batch_index,
                        start_index=start_index,
                    )
                    batch_results.append(batch_result)
                    if is_final_slice:
                        aggregated = _aggregate_counts(batch_results)
                        final_status: CollectorJobStatus = (
                            "partial"
                            if any(r.status == "partial" for r in batch_results)
                            else "succeeded"
                        )
                        completed_at = max(utc_now(), job.started_at)
                        await CollectorJobRepository(session).finalize(
                            job.id,
                            status=final_status,
                            completed_at=completed_at,
                            records_received=aggregated.records_received,
                            records_inserted=aggregated.records_inserted,
                            records_updated=aggregated.records_updated,
                            records_skipped=aggregated.records_skipped,
                            error_code=None,
                        )
        except asyncio.CancelledError:
            if timeout_cm is not None and timeout_cm.expired():
                raise
            await self._finalize_failure_safely(
                job.id,
                status="cancelled",
                error_code="COLLECTOR_CANCELLED",
                counts=_aggregate_counts(batch_results),
            )
            raise
        except TimeoutError:
            # Let the outer timeout boundary finalize the job status once so we
            # don't double-finalize inside _run_collect_query.
            raise
        except ToolNetError as exc:
            await self._finalize_failure_safely(
                job.id,
                status="failed",
                error_code=exc.code,
                counts=_aggregate_counts(batch_results),
            )
            raise
        except SQLAlchemyError:
            await self._finalize_failure_safely(
                job.id,
                status="failed",
                error_code=DatabaseError.code,
                counts=_aggregate_counts(batch_results),
            )
            raise DatabaseError() from None
        except (ValueError, TypeError, RuntimeError, OSError):
            await self._finalize_failure_safely(
                job.id,
                status="failed",
                error_code=CollectorError.code,
                counts=_aggregate_counts(batch_results),
            )
            raise CollectorError() from None

        aggregated = _aggregate_counts(batch_results)
        job_status: CollectorJobStatus = (
            "partial"
            if any(r.status == "partial" for r in batch_results)
            else "succeeded"
        )
        all_skipped: list[SkippedRecord] = [
            item for result in batch_results for item in result.skipped_records
        ]
        logger.info(
            "collector_job_completed",
            job_id=str(job.id),
            provider=provider,
            operation=operation,
            status=job_status,
            received=aggregated.records_received,
            inserted=aggregated.records_inserted,
            updated=aggregated.records_updated,
            skipped=aggregated.records_skipped,
        )
        return CollectionResult(
            job_id=job.id,
            idempotency_key=job.idempotency_key,
            batch_ids=[r.batch_id for r in batch_results],
            provider=provider,
            operation=operation,
            query_fingerprint=query_fingerprint,
            status=job_status,
            started_at=job.started_at,
            completed_at=completed_at,
            counts=aggregated,
            skipped_records=all_skipped,
            idempotent_replay=all(r.idempotent_replay for r in batch_results),
            gateway_requests_made=gateway_requests_made,
            cache_state=cache_state,
            error_code=None,
        )

    async def _finalize_failure_safely(
        self,
        job_id: UUID,
        *,
        status: str,
        error_code: str,
        counts: IngestionCounts,
    ) -> None:
        async def _write_status() -> None:
            async with self._session_factory() as session:
                await CollectorJobRepository(session).finalize(
                    job_id,
                    status=status,
                    completed_at=utc_now(),
                    records_received=counts.records_received,
                    records_inserted=counts.records_inserted,
                    records_updated=counts.records_updated,
                    records_skipped=counts.records_skipped,
                    error_code=error_code,
                )

        try:
            await asyncio.shield(asyncio.wait_for(_write_status(), timeout=2.0))
        except (SQLAlchemyError, TimeoutError, OSError, asyncio.CancelledError):
            logger.warning(
                "collector_job_finalize_failed",
                job_id=str(job_id),
                status=status,
                error_code=error_code,
            )

    def _resolve_batch_size(self, requested: int | None) -> int:
        if requested is None:
            return self.settings.collector_batch_size
        if requested < 1 or requested > self.settings.collector_batch_size:
            raise CollectorInputError()
        return requested

    def _require_permitted_search_service(self) -> SearchService:
        service = self.search_service or SearchService(GatewayClient(self.settings))
        gateway = getattr(service, "gateway", None)
        transport = getattr(gateway, "_transport", None)
        if not isinstance(transport, httpx.MockTransport) and (
            not self.settings.collector_live_requests_enabled
            or not self.settings.ads_live_requests_enabled
        ):
            raise LiveRequestsDisabledError()
        return service


def _aggregate_counts(results: Sequence[BatchResult]) -> IngestionCounts:
    return IngestionCounts(
        records_received=sum(r.counts.records_received for r in results),
        records_inserted=sum(r.counts.records_inserted for r in results),
        records_updated=sum(r.counts.records_updated for r in results),
        records_skipped=sum(r.counts.records_skipped for r in results),
        records_failed=sum(r.counts.records_failed for r in results),
        observations_inserted=sum(r.counts.observations_inserted for r in results),
        fanpages_upserted=sum(r.counts.fanpages_upserted for r in results),
        creatives_upserted=sum(r.counts.creatives_upserted for r in results),
        domains_upserted=sum(r.counts.domains_upserted for r in results),
        verified_domain_links=sum(r.counts.verified_domain_links for r in results),
    )
