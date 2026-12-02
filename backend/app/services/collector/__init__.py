"""Demand-driven ADS collector and batch ingestion domain."""

from backend.app.services.collector.deduplication import (
    normalize_product_domain,
    prepare_batch,
)
from backend.app.services.collector.exceptions import (
    CollectorDisabledError,
    CollectorError,
    CollectorInputError,
    CollectorTimeoutError,
    DuplicateCollectorJobError,
    InvalidAdvertisementError,
    JobLeaseLostError,
    RetentionDisabledError,
    SourceStorageDeniedError,
    SyncDeadlineExceededError,
    SyncDisabledError,
)
from backend.app.services.collector.ingestion import BatchIngestionCoordinator
from backend.app.services.collector.lifecycle import (
    InterruptedJobsReport,
    JobDescriptor,
    JobLifecycleService,
)
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
)
from backend.app.services.collector.retention import (
    RetentionCleanupRequest,
    RetentionReport,
    RetentionService,
)
from backend.app.services.collector.schemas import (
    BatchResult,
    CollectionRequest,
    CollectionResult,
    IngestAdsRequest,
    IngestionCounts,
    IngestSearchRequest,
    SkippedRecord,
)
from backend.app.services.collector.service import CollectorService
from backend.app.services.collector.synchronization import (
    AdsSynchronizationService,
    SyncOperation,
    SyncRequest,
    SyncResult,
)

__all__ = [
    "AdsSynchronizationService",
    "BatchIngestionCoordinator",
    "BatchResult",
    "CollectionRequest",
    "CollectionResult",
    "CollectorDisabledError",
    "CollectorError",
    "CollectorInputError",
    "CollectorService",
    "CollectorTimeoutError",
    "DuplicateCollectorJobError",
    "IngestAdsRequest",
    "IngestSearchRequest",
    "IngestionCounts",
    "InterruptedJobsReport",
    "InvalidAdvertisementError",
    "JobDescriptor",
    "JobLeaseLostError",
    "JobLifecycleService",
    "RetentionCleanupRequest",
    "RetentionDisabledError",
    "RetentionReport",
    "RetentionService",
    "SkippedRecord",
    "SourcePolicyRegistry",
    "SourceStorageDeniedError",
    "SourceStoragePolicy",
    "SyncDeadlineExceededError",
    "SyncDisabledError",
    "SyncOperation",
    "SyncRequest",
    "SyncResult",
    "normalize_product_domain",
    "prepare_batch",
]
