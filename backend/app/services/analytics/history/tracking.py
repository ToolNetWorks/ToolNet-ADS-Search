"""Bounded tracking maintenance over real persisted observations; no invented scans."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.app.db.health import check_search_database
from backend.app.db.session import session_transaction
from backend.app.repositories.duplicates import DuplicateRepository
from backend.app.repositories.scoring import ScoringRepository
from backend.app.services.analytics.duplicate.service import DuplicateDetectionService
from backend.app.services.analytics.scoring.service import AdScoringService
from backend.app.services.collector.policy import SourcePolicyRegistry


class TrackingRefreshService:
    def __init__(
        self,
        policies: SourcePolicyRegistry,
        scoring: AdScoringService,
        duplicate_service: DuplicateDetectionService | None = None,
    ) -> None:
        self.policies = policies
        self.scoring = scoring
        self.duplicate_service = duplicate_service or DuplicateDetectionService(
            settings=scoring.settings,
            policy_registry=policies,
            session_factory=session_transaction,
        )

    async def run_once(self) -> dict[str, str | int]:
        now = datetime.now(UTC)
        permitted = self.policies.storable_providers()
        countries = self.policies.allowed_countries_by_provider()
        async with session_transaction() as session:
            await check_search_database(session)
            due_dup_ids = await DuplicateRepository(session).list_due_duplicate_ids(
                permitted_providers=permitted,
                provider_allowed_countries=countries,
                evaluated_at=now,
                limit=25,
            )
        if not permitted:
            return {"status": "blocked_source_policy", "processed": 0}

        dup_analyzed = 0
        groups_persisted = 0
        if due_dup_ids:
            dup_result = await self.duplicate_service.analyze_advertisement_batch(
                advertisement_ids=due_dup_ids,
                batch_size=len(due_dup_ids),
            )
            dup_analyzed = dup_result.analyzed_ad_count
            groups_persisted = dup_result.groups_persisted

        async with session_transaction() as session:
            score_ids = await ScoringRepository(session).list_due_tracking_ids(
                permitted_providers=permitted,
                provider_allowed_countries=countries,
                evaluated_at=now,
                limit=25,
            )
        if not score_ids and dup_analyzed == 0:
            return {"status": "idle", "processed": 0}

        evaluated_count = 0
        if score_ids:
            result = await self.scoring.score_advertisement_batch(
                advertisement_ids=score_ids, limit=25, persist=True, as_of=now
            )
            evaluated_count = result.evaluated_count

        return {
            "status": "completed",
            "processed": max(evaluated_count, dup_analyzed),
            "scored": evaluated_count,
            "duplicate_analyzed": dup_analyzed,
            "groups_persisted": groups_persisted,
        }
