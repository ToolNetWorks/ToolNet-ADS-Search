"""Policy-enforced Smart Randomization & Diversity Discovery Feed repository."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Integer,
    String,
    and_,
    case,
    cast,
    exists,
    func,
    literal,
    or_,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Advertisement, Creative, CreativeGroupMember
from backend.app.repositories.ad_search import (
    AdSearchRepository,
    LocalAdSearchCriteria,
    LocalAdSearchRow,
)

DEFAULT_CANDIDATE_POOL_LIMIT = 2000
MAX_EXCLUDE_LIBRARY_IDS = 200


@dataclass(frozen=True)
class DiscoveryFeedPolicy:
    """Admin-controlled ranking & diversity switches for Shared Discovery Feed."""

    prioritize_active: bool = True
    prioritize_media: bool = True
    prioritize_recent: bool = True
    prioritize_scored: bool = True
    diversity_enabled: bool = True


@dataclass(frozen=True)
class DiscoveryFeedCursorKey:
    """Keyset cursor boundary across one seeded Discovery Feed session."""

    seen_tier: int
    final_score: int
    ad_id: UUID


@dataclass(frozen=True)
class DiscoveryFeedPage:
    """Hydrated Discovery Feed page plus deterministic cursor tail metadata."""

    rows: tuple[LocalAdSearchRow, ...]
    has_more: bool
    last_entry: DiscoveryFeedCursorKey | None = None


class DiscoveryFeedRepository:
    """Serve bounded, diverse, seed-deterministic Discovery pages over shared Neon."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def fetch_feed(
        self,
        *,
        criteria: LocalAdSearchCriteria,
        seed: str,
        exclude_library_ids: tuple[str, ...] = (),
        policy: DiscoveryFeedPolicy | None = None,
        cursor_key: DiscoveryFeedCursorKey | None = None,
        candidate_pool_limit: int = DEFAULT_CANDIDATE_POOL_LIMIT,
    ) -> DiscoveryFeedPage:
        """Select a diversified seeded page via keyset cursor and bulk hydrate rows."""
        if not criteria.permitted_providers:
            return DiscoveryFeedPage(rows=(), has_more=False, last_entry=None)
        if criteria.page_size < 1:
            raise ValueError("page_size must be at least 1.")

        active_policy = policy or DiscoveryFeedPolicy()
        bounded_excludes = tuple(
            dict.fromkeys(item.strip() for item in exclude_library_ids if item.strip())
        )[:MAX_EXCLUDE_LIBRARY_IDS]

        if criteria.query_timeout_ms is not None:
            if criteria.query_timeout_ms < 1:
                raise ValueError("query_timeout_ms must be positive.")
            await self.session.execute(
                text("SELECT set_config('statement_timeout', :ms, true)"),
                {"ms": str(criteria.query_timeout_ms)},
            )

        search_repo = AdSearchRepository(self.session)
        base_stmt, predicates, score_alias, score_valid_pred, self_cgm = (
            search_repo.build_discovery_filter_context(criteria)
        )

        seen_tier_expr = (
            case(
                (Advertisement.library_id.in_(bounded_excludes), literal(1)),
                else_=literal(0),
            )
            if bounded_excludes
            else literal(0)
        )
        active_bonus_expr = (
            case((Advertisement.status == "active", literal(1500)), else_=literal(0))
            if active_policy.prioritize_active
            else literal(0)
        )
        media_exists = exists(
            select(1)
            .where(
                Creative.advertisement_id == Advertisement.id,
                Creative.media_url.is_not(None),
            )
            .correlate(Advertisement)
        )
        media_bonus_expr = (
            case((media_exists, literal(1800)), else_=literal(0))
            if active_policy.prioritize_media
            else literal(0)
        )
        recent_cutoff = criteria.evaluated_at - timedelta(days=7)
        recent_bonus_expr = (
            case((Advertisement.last_seen_at >= recent_cutoff, literal(1200)), else_=literal(0))
            if active_policy.prioritize_recent
            else literal(0)
        )
        score_bonus_expr = (
            case(
                (
                    score_valid_pred,
                    literal(600)
                    + cast(
                        func.least(
                            400,
                            func.coalesce(
                                score_alias.scaling_score, score_alias.burst_index, 0
                            )
                            * 4,
                        ),
                        Integer,
                    ),
                ),
                else_=literal(0),
            )
            if active_policy.prioritize_scored
            else literal(0)
        )
        hash_input = func.concat(
            literal(seed), literal(":"), cast(Advertisement.id, String)
        )
        hash_jitter_expr = cast(
            func.mod(func.abs(cast(func.hashtext(hash_input), BigInteger)), 10_000),
            Integer,
        )
        base_score_expr = (
            active_bonus_expr
            + media_bonus_expr
            + recent_bonus_expr
            + score_bonus_expr
            + hash_jitter_expr
        )

        fanpage_bucket_expr = func.coalesce(
            Advertisement.platform
            + literal(":")
            + func.nullif(Advertisement.page_id, literal("")),
            cast(Advertisement.id, String),
        )
        if self_cgm is not None:
            creative_group_expr = self_cgm.group_id
        else:
            creative_group_expr = (
                select(CreativeGroupMember.group_id)
                .where(
                    CreativeGroupMember.advertisement_id == Advertisement.id,
                    CreativeGroupMember.algorithm_version
                    == criteria.duplicate_algorithm_version,
                )
                .limit(1)
                .correlate(Advertisement)
                .scalar_subquery()
            )
        creative_bucket_expr = func.coalesce(
            cast(creative_group_expr, String),
            func.nullif(Advertisement.title_normalized, literal("")),
            cast(Advertisement.id, String),
        )

        candidate_pool = (
            base_stmt.with_only_columns(
                Advertisement.id.label("id"),
                seen_tier_expr.label("seen_tier"),
                base_score_expr.label("base_score"),
                fanpage_bucket_expr.label("fanpage_bucket"),
                creative_bucket_expr.label("creative_bucket"),
            )
            .where(*predicates)
            .order_by(
                seen_tier_expr.asc(),
                base_score_expr.desc(),
                Advertisement.id.desc(),
            )
            .limit(max(criteria.page_size + 1, candidate_pool_limit))
            .cte("discovery_candidate_pool")
        )

        fp_rank = func.row_number().over(
            partition_by=[candidate_pool.c.seen_tier, candidate_pool.c.fanpage_bucket],
            order_by=[candidate_pool.c.base_score.desc(), candidate_pool.c.id.desc()],
        )
        cg_rank = func.row_number().over(
            partition_by=[candidate_pool.c.seen_tier, candidate_pool.c.creative_bucket],
            order_by=[candidate_pool.c.base_score.desc(), candidate_pool.c.id.desc()],
        )
        fp_penalty = 4000 if active_policy.diversity_enabled else 0
        cg_penalty = 5000 if active_policy.diversity_enabled else 0
        final_score_expr = cast(
            candidate_pool.c.base_score
            - ((fp_rank - 1) * fp_penalty)
            - ((cg_rank - 1) * cg_penalty),
            BigInteger,
        )
        ranked = select(
            candidate_pool.c.id.label("id"),
            candidate_pool.c.seen_tier.label("seen_tier"),
            final_score_expr.label("final_score"),
        ).cte("discovery_ranked_pool")

        outer_stmt = select(
            ranked.c.id,
            ranked.c.seen_tier,
            ranked.c.final_score,
        )
        if cursor_key is not None:
            outer_stmt = outer_stmt.where(
                or_(
                    ranked.c.seen_tier > cursor_key.seen_tier,
                    and_(
                        ranked.c.seen_tier == cursor_key.seen_tier,
                        ranked.c.final_score < cursor_key.final_score,
                    ),
                    and_(
                        ranked.c.seen_tier == cursor_key.seen_tier,
                        ranked.c.final_score == cursor_key.final_score,
                        ranked.c.id < cursor_key.ad_id,
                    ),
                )
            )

        raw_entries = (
            await self.session.execute(
                outer_stmt.order_by(
                    ranked.c.seen_tier.asc(),
                    ranked.c.final_score.desc(),
                    ranked.c.id.desc(),
                ).limit(criteria.page_size + 1)
            )
        ).all()

        has_more = len(raw_entries) > criteria.page_size
        page_entries = raw_entries[: criteria.page_size]
        if not page_entries:
            return DiscoveryFeedPage(rows=(), has_more=False, last_entry=None)

        ordered_ids = [entry.id for entry in page_entries]
        hydrated = await search_repo.fetch_rows_by_ordered_ids(
            ordered_ids, criteria=criteria
        )
        tail = page_entries[-1]
        last_key = DiscoveryFeedCursorKey(
            seen_tier=int(tail.seen_tier),
            final_score=int(tail.final_score),
            ad_id=tail.id,
        )
        return DiscoveryFeedPage(rows=hydrated, has_more=has_more, last_entry=last_key)
