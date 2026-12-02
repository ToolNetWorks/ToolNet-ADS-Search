"""Small, session-scoped data access objects; repositories never commit."""

from backend.app.repositories.ad_search import AdSearchRepository
from backend.app.repositories.admin import (
    AdminAuditRepository,
    AdminBenchmarkRepository,
    AdminOperationsRepository,
    AdminPolicyRepository,
)
from backend.app.repositories.advertisements import AdvertisementRepository
from backend.app.repositories.base import BaseRepository
from backend.app.repositories.campaign import (
    CampaignSourceRepository,
    InMemoryCampaignDraftStore,
    PostgresCampaignDraftStore,
)
from backend.app.repositories.creatives import CreativeRepository
from backend.app.repositories.discovery import DiscoveryRepository
from backend.app.repositories.domains import DomainRepository
from backend.app.repositories.duplicates import DuplicateRepository
from backend.app.repositories.estimation import EstimationRepository
from backend.app.repositories.fanpages import FanpageRepository
from backend.app.repositories.history import HistoryRepository
from backend.app.repositories.history_favorites import (
    FavoriteAdHydrationRepository,
    InMemoryFavoritesRepository,
    InMemorySearchHistoryRepository,
    PostgresFavoritesRepository,
    PostgresSearchHistoryRepository,
)
from backend.app.repositories.ingestion import (
    CollectorJobRepository,
    IngestionBatchRepository,
)
from backend.app.repositories.metric_evidence import MetricEvidenceRepository
from backend.app.repositories.observations import AdvertisementObservationRepository
from backend.app.repositories.retention import RetentionRepository
from backend.app.repositories.scoring import ScoringRepository
from backend.app.repositories.sources import AdvertisementSourceRepository
from backend.app.repositories.subscriptions import (
    PaymentRepository,
    PostgresMediaDownloadLedger,
    SubscriptionRepository,
    UsageMeteringRepository,
)
from backend.app.repositories.users import (
    RateLimitRepository,
    SessionRepository,
    TenantRepository,
    UserRepository,
)

__all__ = [
    "AdSearchRepository",
    "AdminAuditRepository",
    "AdminBenchmarkRepository",
    "AdminOperationsRepository",
    "AdminPolicyRepository",
    "AdvertisementObservationRepository",
    "AdvertisementRepository",
    "AdvertisementSourceRepository",
    "BaseRepository",
    "CampaignSourceRepository",
    "CollectorJobRepository",
    "CreativeRepository",
    "DiscoveryRepository",
    "DomainRepository",
    "DuplicateRepository",
    "EstimationRepository",
    "FanpageRepository",
    "FavoriteAdHydrationRepository",
    "HistoryRepository",
    "InMemoryCampaignDraftStore",
    "InMemoryFavoritesRepository",
    "InMemorySearchHistoryRepository",
    "IngestionBatchRepository",
    "MetricEvidenceRepository",
    "PaymentRepository",
    "PostgresCampaignDraftStore",
    "PostgresFavoritesRepository",
    "PostgresMediaDownloadLedger",
    "PostgresSearchHistoryRepository",
    "RateLimitRepository",
    "RetentionRepository",
    "ScoringRepository",
    "SessionRepository",
    "SubscriptionRepository",
    "TenantRepository",
    "UsageMeteringRepository",
    "UserRepository",
]
