"""Bounded tracking maintenance over real persisted observations; no invented scans."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.app.db.health import check_search_database
from backend.app.db.session import session_transaction
from backend.app.repositories.scoring import ScoringRepository
from backend.app.services.analytics.scoring.service import AdScoringService
from backend.app.services.collector.policy import SourcePolicyRegistry


class TrackingRefreshService:
    def __init__(
        self, policies: SourcePolicyRegistry, scoring: AdScoringService
    ) -> None:
        self.policies = policies
        self.scoring = scoring

    async def run_once(self) -> dict[str, str | int]:
        now = datetime.now(UTC)
        permitted = self.policies.storable_providers()
        async with session_transaction() as session:
            await check_search_database(session)
            ids = await ScoringRepository(session).list_due_tracking_ids(
                permitted_providers=permitted,
                provider_allowed_countries=self.policies.allowed_countries_by_provider(),
                evaluated_at=now,
                limit=25,
            )
        if not permitted:
            return {"status": "blocked_source_policy", "processed": 0}
        if not ids:
            return {"status": "idle", "processed": 0}
        result = await self.scoring.score_advertisement_batch(
            advertisement_ids=ids, limit=25, persist=True, as_of=now
        )
        return {"status": "completed", "processed": result.evaluated_count}
