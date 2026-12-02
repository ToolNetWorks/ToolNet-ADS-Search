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
    SourceStorageDeniedError,
)
from backend.app.services.collector.ingestion import BatchIngestionCoordinator
from backend.app.services.collector.policy import (
    SourcePolicyRegistry,
    SourceStoragePolicy,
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

__all__ = [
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
    "InvalidAdvertisementError",
    "SkippedRecord",
    "SourcePolicyRegistry",
    "SourceStorageDeniedError",
    "SourceStoragePolicy",
    "normalize_product_domain",
    "prepare_batch",
]
