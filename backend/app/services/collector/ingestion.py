from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.providers.gateway.schemas import CacheState
from backend.app.repositories.advertisements import (
    AdvertisementRepository,
    AdvertisementUpsert,
)
from backend.app.repositories.creatives import CreativeRepository, CreativeUpsert
from backend.app.repositories.domains import DomainRepository, DomainUpsert
from backend.app.repositories.fanpages import FanpageRepository, FanpageUpsert
from backend.app.repositories.history import (
    AdSnapshotUpsert,
    FanpageSnapshotUpsert,
    HistoryRepository,
)
from backend.app.repositories.ingestion import IngestionBatchRepository
from backend.app.repositories.observations import (
    AdvertisementObservationRepository,
    ObservationInsert,
)
from backend.app.repositories.sources import (
    AdvertisementSourceRepository,
    AdvertisementSourceUpsert,
)
from backend.app.schemas.ads import NormalizedAd
from backend.app.services.analytics.estimation.benchmarks import BenchmarkRegistry
from backend.app.services.collector.deduplication import (
    PreparedBatch,
    prepare_batch,
)
from backend.app.services.collector.exceptions import (
    DuplicateCollectorJobError,
    InvalidAdvertisementError,
)
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.collector.provenance import (
    build_ad_snapshot_state_fingerprint,
    build_batch_idempotency_key,
    build_fanpage_metadata_fingerprint,
    utc_now,
)
from backend.app.services.collector.schemas import (
    BatchResult,
    IngestionCounts,
    SkippedRecord,
)


class BatchIngestionCoordinator:
    """Persist one validated, deduplicated ad batch inside a caller transaction."""

    def __init__(self, *, benchmarks: BenchmarkRegistry | None = None, policy_registry: SourcePolicyRegistry | None = None) -> None:
        self.benchmarks = benchmarks or BenchmarkRegistry()
        self.policy_registry = policy_registry

    async def ingest_batch(
        self,
        session: AsyncSession,
        *,
        job_id: UUID,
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
        batch_index: int,
        start_index: int = 0,
    ) -> BatchResult:
        """Execute O(1)-query batch persistence on the injected transaction session."""

        prepared = prepare_batch(
            raw_records,
            provider=provider,
            platform=platform,
            operation=operation,
            policy=policy,
            default_country_code=default_country_code,
            cache_state=cache_state,
            response_received_at=response_received_at,
            source_observed_at=source_observed_at,
            start_index=start_index,
        )
        batch_key = build_batch_idempotency_key(
            operation=operation,
            batch_index=batch_index,
            records_digest=prepared.records_digest,
        )
        batch_started_at = utc_now()
        batch_repo = IngestionBatchRepository(session)
        batch, created = await batch_repo.claim_or_get(
            collector_job_id=job_id,
            provider=provider,
            operation=operation,
            idempotency_key=batch_key,
            query_fingerprint=query_fingerprint,
            started_at=batch_started_at,
        )
        if not created:
            if batch.status in {"succeeded", "partial"}:
                return BatchResult(
                    batch_id=batch.id,
                    status=batch.status,  # type: ignore[arg-type]
                    counts=IngestionCounts(
                        records_received=batch.records_received,
                        records_inserted=batch.records_inserted,
                        records_updated=batch.records_updated,
                        records_skipped=batch.records_skipped,
                    ),
                    idempotent_replay=True,
                )
            raise DuplicateCollectorJobError()

        if prepared.records_received > 0 and not prepared.ads:
            await batch_repo.finalize(
                batch.id,
                status="failed",
                completed_at=utc_now(),
                records_received=prepared.records_received,
                records_inserted=0,
                records_updated=0,
                records_skipped=prepared.invalid_count,
            )
            raise InvalidAdvertisementError()

        counts, extra_skipped = await self._write_prepared_batch(
            session,
            batch_id=batch.id,
            prepared=prepared,
            provider=provider,
            operation=operation,
            policy=policy,
            query_fingerprint=query_fingerprint,
            reference_time=response_received_at,
            cache_replay=cache_state in {"hit", "stale"},
        )
        all_skipped = [*prepared.skipped_records, *extra_skipped]
        batch_status: Literal["succeeded", "partial"] = (
            "partial" if prepared.invalid_count > 0 else "succeeded"
        )
        await batch_repo.finalize(
            batch.id,
            status=batch_status,
            completed_at=utc_now(),
            records_received=counts.records_received,
            records_inserted=counts.records_inserted,
            records_updated=counts.records_updated,
            records_skipped=counts.records_skipped,
        )
        return BatchResult(
            batch_id=batch.id,
            status=batch_status,
            counts=counts,
            skipped_records=all_skipped,
            idempotent_replay=False,
        )

    async def _write_prepared_batch(
        self,
        session: AsyncSession,
        *,
        batch_id: UUID,
        prepared: PreparedBatch,
        provider: str,
        operation: str,
        policy: SourceStoragePolicy,
        query_fingerprint: str | None,
        reference_time: datetime,
        cache_replay: bool,
    ) -> tuple[IngestionCounts, list[SkippedRecord]]:
        if not prepared.ads:
            return IngestionCounts(), []

        fanpage_repo = FanpageRepository(session)
        ad_repo = AdvertisementRepository(session)
        source_repo = AdvertisementSourceRepository(session)
        creative_repo = CreativeRepository(session)
        domain_repo = DomainRepository(session)
        observation_repo = AdvertisementObservationRepository(session)

        fanpages = await fanpage_repo.upsert_many(
            [
                FanpageUpsert(
                    platform=fp.platform,
                    page_id=fp.page_id,
                    page_name=fp.page_name,
                    has_source_page_name=fp.has_source_page_name,
                    page_url=fp.page_url,
                    avatar_url=fp.avatar_url,
                    followers=fp.followers,
                    likes=fp.likes,
                    observed_at=fp.observed_at,
                    allow_last_seen_advance=fp.allow_last_seen_advance,
                )
                for fp in prepared.fanpages
            ]
        )

        ad_results = await ad_repo.upsert_many(
            [
                AdvertisementUpsert(
                    platform=ad.platform,
                    library_id=ad.library_id,
                    page_id=ad.page_id,
                    title=ad.title,
                    body=ad.body,
                    description=ad.description,
                    cta=ad.cta,
                    landing_url=ad.landing_url,
                    status=ad.status,
                    start_date=ad.start_date,
                    end_date=ad.end_date,
                    publisher_platforms=ad.publisher_platforms,
                    country_code=ad.country_code,
                    language=ad.language,
                    category=ad.category,
                    impressions_min=ad.impressions_min,
                    impressions_max=ad.impressions_max,
                    observed_at=ad.observed_at,
                    allow_last_seen_advance=ad.allow_last_seen_advance,
                )
                for ad in prepared.ads
            ]
        )

        ad_id_by_key = {
            (row.platform, row.library_id): row.id for row in ad_results
        }
        conflicts = [SkippedRecord(index=index, library_id=ad.library_id, reason="page_identity_conflict")
                     for index, ad in enumerate(prepared.ads) if (ad.platform, ad.library_id) not in ad_id_by_key]
        if conflicts:
            prepared = replace(prepared,
                ads=[ad for ad in prepared.ads if (ad.platform, ad.library_id) in ad_id_by_key],
                creatives=[cr for cr in prepared.creatives if (cr.platform, cr.library_id) in ad_id_by_key])
        inserted = sum(1 for row in ad_results if row.was_inserted)
        updated = sum(1 for row in ad_results if row.was_updated)
        unchanged_skipped: list[SkippedRecord] = []
        for idx, row in enumerate(ad_results):
            if not row.was_inserted and not row.was_updated:
                unchanged_skipped.append(
                    SkippedRecord(
                        index=idx,
                        library_id=row.library_id,
                        reason="older_snapshot_or_unchanged",
                    )
                )

        perm_status, ret_policy, ret_expires, perm_meta = (
            SourcePolicyRegistry.build_provenance_fields(
                policy, reference_time=reference_time
            )
        )
        await source_repo.upsert_many(
            [
                AdvertisementSourceUpsert(
                    advertisement_id=ad_id_by_key[(ad.platform, ad.library_id)],
                    ingestion_batch_id=batch_id,
                    provider=provider,
                    provider_record_id=ad.library_id,
                    operation=operation,
                    query_fingerprint=query_fingerprint,
                    permission_status=perm_status,
                    permission_metadata=perm_meta,
                    retention_policy=ret_policy,
                    retention_expires_at=(
                        SourcePolicyRegistry.build_provenance_fields(policy, reference_time=ad.observed_at)[2]
                        if ad.allow_last_seen_advance else ret_expires
                    ),
                    observed_at=ad.observed_at,
                    allow_last_seen_advance=ad.allow_last_seen_advance,
                )
                for ad in prepared.ads
            ]
        )

        creatives_upserted = await creative_repo.upsert_many(
            [
                CreativeUpsert(
                    advertisement_id=ad_id_by_key[(cr.platform, cr.library_id)],
                    source_provider=cr.source_provider,
                    provider_creative_id=cr.provider_creative_id,
                    media_type=cr.media_type,
                    media_url=cr.media_url,
                    media_url_kind=cr.media_url_kind,
                    thumbnail_url=cr.thumbnail_url,
                    width=cr.width,
                    height=cr.height,
                    duration_seconds=cr.duration_seconds,
                    sha256=cr.sha256,
                    perceptual_hash=cr.perceptual_hash,
                    perceptual_hash_algorithm=cr.perceptual_hash_algorithm,
                    observed_at=cr.observed_at,
                    allow_last_seen_advance=cr.allow_last_seen_advance,
                )
                for cr in prepared.creatives
            ]
        )

        domains = await domain_repo.upsert_many(
            [
                DomainUpsert(
                    hostname=d.hostname,
                    registrable_domain=d.registrable_domain,
                    verification_status="unverified",
                    verification_provider=None,
                    verification_reference=None,
                    observed_at=d.observed_at,
                    allow_last_seen_advance=d.allow_last_seen_advance,
                )
                for d in prepared.domains
            ]
        )
        verified_links: list[tuple[UUID, UUID]] = []
        for ad in prepared.ads:
            if ad.domain_hostname is None:
                continue
            domain_row = domains.get(ad.domain_hostname)
            if domain_row is not None and domain_row.verification_status == "verified":
                verified_links.append(
                    (ad_id_by_key[(ad.platform, ad.library_id)], domain_row.id)
                )
        verified_domain_links = await domain_repo.link_verified_advertisements(
            verified_links
        )

        observations_inserted = 0
        verified_domain_id_by_host = {
            host: row.id
            for host, row in domains.items()
            if row.verification_status == "verified"
        }
        if policy.allow_observations:
            observations_inserted = await observation_repo.insert_many_ignore_conflicts(
                [
                    ObservationInsert(
                        advertisement_id=ad_id_by_key[(ad.platform, ad.library_id)],
                        provider=ad.observation.provider,
                        observed_at=ad.observation.observed_at,
                        source_updated_at=ad.observation.source_updated_at,
                        status=ad.observation.status,
                        start_date=ad.observation.start_date,
                        end_date=ad.observation.end_date,
                        impressions_min=ad.observation.impressions_min,
                        impressions_max=ad.observation.impressions_max,
                        source_metadata=ad.observation.source_metadata,
                        observation_fingerprint=ad.observation.observation_fingerprint,
                        is_verified_observation=ad.observation.is_verified_observation,
                        creative_count=ad.observation.creative_count,
                    )
                    for ad in prepared.ads
                ]
            )
            await self._record_tracking_snapshots(
                session=session,
                prepared=prepared,
                provider=provider,
                ad_id_by_key=ad_id_by_key,
                fanpages=fanpages,
                verified_domain_id_by_host=verified_domain_id_by_host,
            )

        metric_records = [
            (ad_id_by_key[(ad.platform, ad.library_id)], metric)
            for ad in prepared.ads if ad.observation.is_verified_observation
            for metric in ad.metric_evidence
        ]
        if metric_records:
            from backend.app.services.analytics.estimation.ingestion import (
                ingest_metric_evidence_batch,
                refresh_ingested_analytics,
            )

            changed_records = await ingest_metric_evidence_batch(
                session, records=metric_records, policy=policy, retention_expires_at=ret_expires,
                cache_replay=cache_replay,
            )
            await refresh_ingested_analytics(session, records=changed_records,
                policy_registry=self.policy_registry or SourcePolicyRegistry({policy.provider:policy}),
                benchmarks=self.benchmarks, evaluated_at=reference_time)

        total_skipped = (
            len(conflicts) + prepared.invalid_count + prepared.duplicate_count + len(unchanged_skipped)
        )
        counts = IngestionCounts(
            records_received=prepared.records_received,
            records_inserted=inserted,
            records_updated=updated,
            records_skipped=total_skipped,
            records_failed=prepared.invalid_count + len(conflicts),
            observations_inserted=observations_inserted,
            fanpages_upserted=len(fanpages),
            creatives_upserted=creatives_upserted,
            domains_upserted=len(domains),
            verified_domain_links=verified_domain_links,
        )
        return counts, [*unchanged_skipped, *conflicts]

    async def _record_tracking_snapshots(
        self,
        *,
        session: AsyncSession,
        prepared: PreparedBatch,
        provider: str,
        ad_id_by_key: Mapping[tuple[str, str], UUID],
        fanpages: Mapping[tuple[str, str], Any],
        verified_domain_id_by_host: Mapping[str, UUID],
    ) -> None:
        ad_snapshots: list[AdSnapshotUpsert] = []
        verified_fp_keys: set[tuple[str, str]] = set()
        for ad in prepared.ads:
            obs = ad.observation
            if not obs.is_verified_observation:
                continue
            ad_id = ad_id_by_key[(ad.platform, ad.library_id)]
            verified_dom_ids: tuple[UUID, ...] = ()
            verified_dom_hosts: tuple[str, ...] = ()
            if ad.domain_hostname is not None and ad.domain_hostname in verified_domain_id_by_host:
                verified_dom_ids = (verified_domain_id_by_host[ad.domain_hostname],)
                verified_dom_hosts = (ad.domain_hostname,)
            obs_utc = obs.observed_at.astimezone(UTC)
            state_fp = build_ad_snapshot_state_fingerprint(
                platform=ad.platform,
                library_id=ad.library_id,
                provider=provider,
                page_id=ad.page_id,
                status=ad.status,
                start_date=ad.start_date,
                end_date=ad.end_date,
                impressions_min=ad.impressions_min,
                impressions_max=ad.impressions_max,
                creative_count=obs.creative_count,
                creative_signature=obs.creative_signature,
                verified_domain_hosts=verified_dom_hosts,
                observed_scope=obs.observed_scope,
            )
            ad_snapshots.append(
                AdSnapshotUpsert(
                    advertisement_id=ad_id,
                    platform=ad.platform,
                    library_id=ad.library_id,
                    provider=provider,
                    page_id=ad.page_id,
                    snapshot_date=obs_utc.date(),
                    observed_at=obs_utc,
                    source_updated_at=obs.source_updated_at,
                    status=ad.status,
                    start_date=ad.start_date,
                    end_date=ad.end_date,
                    impressions_min=ad.impressions_min,
                    impressions_max=ad.impressions_max,
                    creative_count=obs.creative_count,
                    creative_signature=obs.creative_signature,
                    observed_scope=obs.observed_scope,
                    data_quality=obs.data_quality,
                    evidence=obs.source_metadata,
                    state_fingerprint=state_fp,
                    verified_domain_ids=verified_dom_ids,
                )
            )
            if ad.page_id is not None:
                verified_fp_keys.add((ad.platform, ad.page_id))

        if not ad_snapshots:
            return

        history_repo = HistoryRepository(session)
        await history_repo.record_ad_snapshots_batch(ad_snapshots)

        fp_snapshots: list[FanpageSnapshotUpsert] = []
        for fp in prepared.fanpages:
            fp_key = (fp.platform, fp.page_id)
            if fp_key not in verified_fp_keys or not fp.allow_last_seen_advance:
                continue
            fp_row = fanpages.get(fp_key)
            if fp_row is None:
                continue
            obs_utc = fp.observed_at.astimezone(UTC)
            resolved_name = fp.page_name if fp.has_source_page_name else fp_row.page_name
            meta_fp = build_fanpage_metadata_fingerprint(
                platform=fp.platform,
                page_id=fp.page_id,
                provider=provider,
                page_name=resolved_name,
                followers=fp.followers,
                likes=fp.likes,
            )
            fp_snapshots.append(
                FanpageSnapshotUpsert(
                    fanpage_id=fp_row.id,
                    platform=fp.platform,
                    page_id=fp.page_id,
                    provider=provider,
                    snapshot_date=obs_utc.date(),
                    observed_at=obs_utc,
                    page_name=resolved_name,
                    followers=fp.followers,
                    likes=fp.likes,
                    metadata_fingerprint=meta_fp,
                )
            )
        if fp_snapshots:
            await history_repo.record_fanpage_snapshots_batch(fp_snapshots)
