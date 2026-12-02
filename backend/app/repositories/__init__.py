"""Small, session-scoped data access objects; repositories never commit."""

from backend.app.repositories.advertisements import AdvertisementRepository
from backend.app.repositories.base import BaseRepository
from backend.app.repositories.creatives import CreativeRepository
from backend.app.repositories.domains import DomainRepository
from backend.app.repositories.fanpages import FanpageRepository
from backend.app.repositories.ingestion import (
    CollectorJobRepository,
    IngestionBatchRepository,
)
from backend.app.repositories.observations import AdvertisementObservationRepository
from backend.app.repositories.sources import AdvertisementSourceRepository

__all__ = [
    "AdvertisementObservationRepository",
    "AdvertisementRepository",
    "AdvertisementSourceRepository",
    "BaseRepository",
    "CollectorJobRepository",
    "CreativeRepository",
    "DomainRepository",
    "FanpageRepository",
    "IngestionBatchRepository",
]
