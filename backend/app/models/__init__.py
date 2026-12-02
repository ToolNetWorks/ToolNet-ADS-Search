"""ADS Search persistence models; imported explicitly by migrations, not the API."""

from backend.app.models.admin import (
    AdminAuditLogRow,
    AdminPolicyConfigRow,
    BenchmarkRecordRow,
    DiscoveryTelemetryDailyRow,
)
from backend.app.models.advertisement import Advertisement
from backend.app.models.advertisement_source import AdvertisementSource
from backend.app.models.creative import Creative
from backend.app.models.domain import Domain
from backend.app.models.duplicate import CreativeGroup, CreativeGroupMember
from backend.app.models.estimation import (
    AdvertisementAnalytics,
    AdvertisementMetricEstimate,
    AdvertisementMetricEvidence,
)
from backend.app.models.fanpage import Fanpage
from backend.app.models.history import (
    AdTrackingSnapshot,
    CreativeGroupSnapshotMember,
    CreativeGroupSnapshotRecord,
    FanpageTrackingSnapshot,
    ad_snapshot_domains,
)
from backend.app.models.ingestion import CollectorJob, IngestionBatch
from backend.app.models.observation import AdvertisementObservation
from backend.app.models.product import AdvertisementProductEvidence
from backend.app.models.scoring import (
    SCORING_ALGORITHM_VERSION,
    SCORING_CONFIG_VERSION,
    AdvertisementScore,
)
from backend.app.models.subscription import (
    MediaDownloadLedgerRow,
    PaymentTransactionRow,
    PaymentWebhookEventRow,
    SubscriptionPlanRow,
    TenantSubscriptionRow,
    UsageDailyCounterRow,
    UsageLedgerEntryRow,
)
from backend.app.models.user import ApiRateLimitBucket, Tenant, User, UserSession
from backend.app.models.user_activity import (
    CampaignDraftRow,
    FavoriteAdvertisementRow,
    FavoriteCollectionItemRow,
    FavoriteCollectionRow,
    SearchHistoryRow,
)

__all__ = [
    "SCORING_ALGORITHM_VERSION",
    "SCORING_CONFIG_VERSION",
    "AdTrackingSnapshot",
    "AdminAuditLogRow",
    "AdminPolicyConfigRow",
    "Advertisement",
    "AdvertisementAnalytics",
    "AdvertisementMetricEstimate",
    "AdvertisementMetricEvidence",
    "AdvertisementObservation",
    "AdvertisementProductEvidence",
    "AdvertisementScore",
    "AdvertisementSource",
    "ApiRateLimitBucket",
    "BenchmarkRecordRow",
    "CampaignDraftRow",
    "CollectorJob",
    "Creative",
    "CreativeGroup",
    "CreativeGroupMember",
    "CreativeGroupSnapshotMember",
    "CreativeGroupSnapshotRecord",
    "DiscoveryTelemetryDailyRow",
    "Domain",
    "Fanpage",
    "FanpageTrackingSnapshot",
    "FavoriteAdvertisementRow",
    "FavoriteCollectionItemRow",
    "FavoriteCollectionRow",
    "IngestionBatch",
    "MediaDownloadLedgerRow",
    "PaymentTransactionRow",
    "PaymentWebhookEventRow",
    "SearchHistoryRow",
    "SubscriptionPlanRow",
    "Tenant",
    "TenantSubscriptionRow",
    "UsageDailyCounterRow",
    "UsageLedgerEntryRow",
    "User",
    "UserSession",
    "ad_snapshot_domains",
]
