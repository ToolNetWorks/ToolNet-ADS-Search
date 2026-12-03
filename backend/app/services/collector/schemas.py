from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.providers.gateway.schemas import CacheState
from backend.app.schemas.ads import NormalizedAd
from backend.app.schemas.search import SearchQuery
from backend.app.services.search.schemas import PageAdsQuery, SearchResponse

CollectorJobStatus = Literal[
    "queued",
    "running",
    "succeeded",
    "partial",
    "failed",
    "cancelled",
]
CollectorOperation = Literal["search", "ingest_search", "ingest_ads"]
DuplicateJobPolicy = Literal["return_existing", "raise"]
StorageRight = Literal["storable", "temporary_cache_only", "denied"]
RetentionPolicyName = Literal["unknown", "allowed", "temporary", "until_expiry"]


class IngestionCounts(BaseModel):
    """Accurate, nonnegative batch and job record counters."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    records_received: int = Field(default=0, ge=0)
    records_inserted: int = Field(default=0, ge=0)
    records_updated: int = Field(default=0, ge=0)
    records_skipped: int = Field(default=0, ge=0)
    records_failed: int = Field(default=0, ge=0)
    observations_inserted: int = Field(default=0, ge=0)
    fanpages_upserted: int = Field(default=0, ge=0)
    creatives_upserted: int = Field(default=0, ge=0)
    domains_upserted: int = Field(default=0, ge=0)
    verified_domain_links: int = Field(default=0, ge=0)


class SkippedRecord(BaseModel):
    """Reason code for an advertisement skipped during validation or deduplication."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    index: int = Field(ge=0)
    library_id: str | None = None
    reason: str = Field(min_length=1, max_length=64)


class CollectionRequest(BaseModel):
    """Mode B request: collect one query page through the Gateway when permitted."""

    model_config = ConfigDict(extra="forbid")

    query: SearchQuery
    platform: str = Field(default="meta", min_length=1, max_length=32)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)
    max_pages: int = Field(default=1, ge=1, le=3)
    batch_size: int | None = Field(default=None, ge=1, le=500)
    on_duplicate: DuplicateJobPolicy = "return_existing"


class IngestSearchRequest(BaseModel):
    """Mode A request: ingest an existing Search Engine response without Gateway calls."""

    model_config = ConfigDict(extra="forbid")

    response: SearchResponse
    query: SearchQuery | PageAdsQuery | None = None
    platform: str = Field(default="meta", min_length=1, max_length=32)
    operation: str = Field(default="ingest_search", min_length=1, max_length=64)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)
    batch_size: int | None = Field(default=None, ge=1, le=500)
    response_received_at: datetime | None = None
    source_observed_at: datetime | None = None
    on_duplicate: DuplicateJobPolicy = "return_existing"

    @model_validator(mode="after")
    def validate_timestamps(self) -> IngestSearchRequest:
        for field_name in ("response_received_at", "source_observed_at"):
            ts = getattr(self, field_name)
            if ts is not None and (ts.tzinfo is None or ts.utcoffset() is None):
                raise ValueError(f"{field_name} must be timezone-aware")
        return self


class IngestAdsRequest(BaseModel):
    """Mode A request: ingest normalized or raw ad records without Gateway calls."""

    model_config = ConfigDict(extra="forbid")

    ads: Sequence[NormalizedAd | dict[str, Any]]
    provider: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    platform: str = Field(default="meta", min_length=1, max_length=32)
    operation: str = Field(default="ingest_ads", min_length=1, max_length=64)
    cache_state: CacheState | None = None
    query_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)
    batch_size: int | None = Field(default=None, ge=1, le=500)
    response_received_at: datetime | None = None
    source_observed_at: datetime | None = None
    on_duplicate: DuplicateJobPolicy = "return_existing"

    @model_validator(mode="after")
    def validate_timestamps(self) -> IngestAdsRequest:
        for field_name in ("response_received_at", "source_observed_at"):
            ts = getattr(self, field_name)
            if ts is not None and (ts.tzinfo is None or ts.utcoffset() is None):
                raise ValueError(f"{field_name} must be timezone-aware")
        return self


class BatchResult(BaseModel):
    """Committed outcome of one bounded ingestion batch."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    batch_id: UUID
    status: Literal["running", "succeeded", "partial", "failed"]
    counts: IngestionCounts
    skipped_records: list[SkippedRecord] = Field(default_factory=list)
    idempotent_replay: bool = False


class CollectionResult(BaseModel):
    """Committed outcome of one collector job."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: UUID
    idempotency_key: str
    batch_ids: list[UUID] = Field(default_factory=list)
    provider: str
    operation: str
    query_fingerprint: str | None = None
    status: CollectorJobStatus
    started_at: datetime
    completed_at: datetime
    counts: IngestionCounts
    skipped_records: list[SkippedRecord] = Field(default_factory=list)
    idempotent_replay: bool = False
    gateway_requests_made: int = Field(default=0, ge=0)
    cache_state: CacheState | None = None
    error_code: str | None = None
