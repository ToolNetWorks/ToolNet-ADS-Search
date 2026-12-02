"""Search History service supporting keyword, image, video, and URL/Reels searches."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from backend.app.repositories.history_favorites import InMemorySearchHistoryRepository
from backend.app.schemas.history_favorites import (
    SearchHistoryRecord,
    SearchHistoryRepositoryProtocol,
    UserWorkspaceContext,
)
from backend.app.schemas.search import SearchQuery
from backend.app.services.history_favorites.exceptions import (
    HistoryEntitlementError,
    HistoryEntryNotFoundError,
    HistoryInvalidQueryError,
)
from backend.app.services.history_favorites.schemas import (
    HistoryRerunResult,
    RecordSearchHistoryInput,
    SearchHistoryItem,
    SearchHistoryPage,
    SearchHistoryQuery,
    decode_history_cursor,
    encode_keyset_cursor,
    stable_fingerprint,
)
from backend.app.services.search.local import LocalSearchService
from backend.app.services.search.local_schemas import (
    LocalFirstSearchRequest,
    LocalSearchQuery,
    SearchExecutionMode,
    UpstreamAccessContext,
)
from backend.app.services.search.orchestration import LocalFirstSearchOrchestrator
from backend.app.services.search.service import SearchService
from backend.app.utils.text_normalization import normalize_search_text
from backend.app.utils.url_safety import public_url_for_storage

_SENSITIVE_VALUE_MARKERS = (
    "access_token=",
    "api_key=",
    "apikey=",
    "authorization=",
    "data:image/",
    "data:video/",
    ";base64,",
)
_SENSITIVE_KEY_WORDS = (
    "token",
    "secret",
    "password",
    "cookie",
    "key",
    "bytes",
    "base64",
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _validate_filter_value(val: Any) -> None:
    if isinstance(val, (bytes, bytearray, memoryview)):
        raise HistoryInvalidQueryError()
    if isinstance(val, str):
        if any(marker in val.casefold() for marker in _SENSITIVE_VALUE_MARKERS):
            raise HistoryInvalidQueryError()
        return
    if isinstance(val, Mapping):
        for sub_k, sub_v in val.items():
            if not isinstance(sub_k, str):
                raise HistoryInvalidQueryError()
            lowered = sub_k.strip().casefold()
            if not lowered or any(word in lowered for word in _SENSITIVE_KEY_WORDS):
                raise HistoryInvalidQueryError()
            _validate_filter_value(sub_v)
        return
    if isinstance(val, (list, tuple, set)):
        for item in val:
            _validate_filter_value(item)


def _sanitize_filters(raw: Mapping[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, val in raw.items():
        lowered = key.strip().casefold()
        if not lowered or any(word in lowered for word in _SENSITIVE_KEY_WORDS):
            raise HistoryInvalidQueryError()
        _validate_filter_value(val)
        cleaned[key.strip()] = val
    return cleaned


def _sanitize_source_url(raw_url: str | None) -> str | None:
    if raw_url is None or not raw_url.strip():
        return None
    lowered = raw_url.casefold()
    if any(marker in lowered for marker in _SENSITIVE_VALUE_MARKERS):
        raise HistoryInvalidQueryError()
    try:
        return public_url_for_storage(raw_url)
    except ValueError:
        raise HistoryInvalidQueryError() from None


def _to_item(record: SearchHistoryRecord) -> SearchHistoryItem:
    return SearchHistoryItem(
        history_id=record.history_id,
        search_type=record.search_type,
        status=record.status,
        returned_count=record.returned_count,
        searched_at=record.searched_at,
        retention_expires_at=record.retention_expires_at,
        keyword=record.keyword,
        image_sha256=record.image_sha256,
        video_sha256=record.video_sha256,
        source_platform=record.source_platform,
        source_video_id=record.source_video_id,
        normalized_source_url=record.normalized_source_url,
        country=record.country,
        mode=record.mode,
        publisher_platforms=record.publisher_platforms,
        selected_filters=record.selected_filters,
        has_replay_query=record.replay_query is not None,
    )


def _query_fingerprint(actor: UserWorkspaceContext, query: SearchHistoryQuery) -> str:
    return stable_fingerprint(
        {
            "tenant_id": str(actor.tenant_id),
            "user_id": str(actor.user_id),
            "keyword": normalize_search_text(query.keyword),
            "search_type": query.search_type,
            "status": query.status,
            "publisher_platform": query.publisher_platform.strip().casefold()
            if query.publisher_platform
            else None,
            "searched_from": query.searched_from.isoformat() if query.searched_from else None,
            "searched_to": query.searched_to.isoformat() if query.searched_to else None,
        }
    )


class SearchHistoryService:
    """Tenant & user-owned search history lifecycle without auto-calling upstream/AI."""

    def __init__(
        self,
        *,
        repository: SearchHistoryRepositoryProtocol | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository: SearchHistoryRepositoryProtocol = (
            repository or InMemorySearchHistoryRepository()
        )
        self._clock = clock or _utc_now

    async def record_search(
        self,
        actor: UserWorkspaceContext,
        data: RecordSearchHistoryInput,
    ) -> SearchHistoryItem:
        if not actor.entitlements.can_use_search_history:
            raise HistoryEntitlementError()
        max_entries = actor.entitlements.max_history_entries
        if max_entries is not None:
            current_count = await self._repository.count_by_owner(
                tenant_id=actor.tenant_id, owner_user_id=actor.user_id
            )
            if current_count >= max_entries:
                raise HistoryEntitlementError()

        now = self._clock().astimezone(UTC)
        retention_expires: datetime | None = None
        if actor.entitlements.history_retention_days is not None:
            retention_expires = now + timedelta(
                days=actor.entitlements.history_retention_days
            )

        sanitized_url = _sanitize_source_url(data.source_url)
        sanitized_filters = _sanitize_filters(data.selected_filters)
        replay_dict = (
            data.replay_query.model_dump(mode="json")
            if data.replay_query is not None
            else None
        )
        keyword = data.keyword.strip() if data.keyword and data.keyword.strip() else None
        search_fragments = [
            keyword or "",
            sanitized_url or "",
            data.source_video_id or "",
            data.source_platform or "",
            " ".join(data.publisher_platforms),
            " ".join(f"{k} {v}" for k, v in sanitized_filters.items() if v is not None),
        ]
        searchable = normalize_search_text(" ".join(search_fragments))[:2000]

        record = SearchHistoryRecord(
            history_id=uuid4(),
            tenant_id=actor.tenant_id,
            owner_user_id=actor.user_id,
            search_type=data.search_type,
            status=data.status,
            returned_count=data.returned_count,
            searched_at=now,
            retention_expires_at=retention_expires,
            keyword=keyword,
            image_sha256=data.image_sha256,
            video_sha256=data.video_sha256,
            source_platform=data.source_platform.strip().casefold()
            if data.source_platform
            else None,
            source_video_id=data.source_video_id,
            normalized_source_url=sanitized_url,
            country=data.country,
            mode=data.mode,
            publisher_platforms=data.publisher_platforms,
            selected_filters=sanitized_filters,
            replay_query=replay_dict,
            searchable_text=searchable,
        )
        saved = await self._repository.add(record)
        return _to_item(saved)

    async def get_entry(
        self, actor: UserWorkspaceContext, history_id: UUID
    ) -> SearchHistoryItem:
        if not actor.entitlements.can_use_search_history:
            raise HistoryEntitlementError()
        record = await self._repository.get_for_owner(
            history_id=history_id, tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )
        now = self._clock().astimezone(UTC)
        if record is None or (
            record.retention_expires_at is not None
            and record.retention_expires_at.astimezone(UTC) <= now
        ):
            raise HistoryEntryNotFoundError()
        return _to_item(record)

    async def list_history(
        self,
        actor: UserWorkspaceContext,
        query: SearchHistoryQuery | None = None,
    ) -> SearchHistoryPage:
        """Return owner-scoped paginated history without making any external API/AI call."""
        if not actor.entitlements.can_use_search_history:
            raise HistoryEntitlementError()
        effective = query or SearchHistoryQuery()
        fingerprint = _query_fingerprint(actor, effective)
        cursor_boundary: tuple[datetime, UUID] | None = None
        if effective.cursor is not None:
            payload = decode_history_cursor(effective.cursor, fingerprint)
            try:
                cursor_boundary = (
                    datetime.fromisoformat(str(payload["dt"])).astimezone(UTC),
                    UUID(str(payload["id"])),
                )
            except (KeyError, ValueError, TypeError):
                raise HistoryInvalidQueryError() from None

        now = self._clock().astimezone(UTC)
        all_records = await self._repository.list_for_owner(
            tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )
        norm_kw = normalize_search_text(effective.keyword)
        norm_pub = (
            effective.publisher_platform.strip().casefold()
            if effective.publisher_platform
            else None
        )
        dt_from = (
            effective.searched_from.astimezone(UTC)
            if effective.searched_from and effective.searched_from.tzinfo is not None
            else (
                effective.searched_from.replace(tzinfo=UTC)
                if effective.searched_from
                else None
            )
        )
        dt_to = (
            effective.searched_to.astimezone(UTC)
            if effective.searched_to and effective.searched_to.tzinfo is not None
            else (
                effective.searched_to.replace(tzinfo=UTC)
                if effective.searched_to
                else None
            )
        )

        filtered: list[SearchHistoryRecord] = []
        for rec in all_records:
            if (
                rec.retention_expires_at is not None
                and rec.retention_expires_at.astimezone(UTC) <= now
            ):
                continue
            if effective.search_type is not None and rec.search_type != effective.search_type:
                continue
            if effective.status is not None and rec.status != effective.status:
                continue
            if norm_pub is not None and norm_pub not in rec.publisher_platforms:
                continue
            rec_dt = rec.searched_at.astimezone(UTC)
            if dt_from is not None and rec_dt < dt_from:
                continue
            if dt_to is not None and rec_dt > dt_to:
                continue
            if norm_kw and norm_kw not in rec.searchable_text:
                continue
            filtered.append(rec)

        filtered.sort(
            key=lambda item: (item.searched_at.astimezone(UTC), str(item.history_id)),
            reverse=True,
        )
        if cursor_boundary is not None:
            bound_dt, bound_id = cursor_boundary
            filtered = [
                item
                for item in filtered
                if (item.searched_at.astimezone(UTC), str(item.history_id))
                < (bound_dt, str(bound_id))
            ]

        has_more = len(filtered) > effective.page_size
        page_items = filtered[: effective.page_size]
        next_cursor = None
        if has_more and page_items:
            last = page_items[-1]
            next_cursor = encode_keyset_cursor(
                "hist.v1.",
                {
                    "fp": fingerprint,
                    "dt": last.searched_at.astimezone(UTC).isoformat(),
                    "id": str(last.history_id),
                },
            )
        return SearchHistoryPage(
            items=tuple(_to_item(item) for item in page_items),
            returned_count=len(page_items),
            has_more=has_more,
            next_cursor=next_cursor,
        )

    async def rerun_entry(
        self,
        actor: UserWorkspaceContext,
        history_id: UUID,
        *,
        local_search_service: LocalSearchService | None = None,
        local_first_orchestrator: LocalFirstSearchOrchestrator | None = None,
        search_service: SearchService | None = None,
        execution_mode: SearchExecutionMode | None = None,
        upstream_access: UpstreamAccessContext | None = None,
    ) -> HistoryRerunResult:
        """Re-execute a stored query through the approved search engine without AI calls."""
        if not actor.entitlements.can_rerun_history_queries:
            raise HistoryEntitlementError()
        executors = sum(
            service is not None
            for service in (
                local_search_service,
                local_first_orchestrator,
                search_service,
            )
        )
        if executors != 1:
            raise HistoryInvalidQueryError()

        record = await self._repository.get_for_owner(
            history_id=history_id, tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )
        now = self._clock().astimezone(UTC)
        if record is None or (
            record.retention_expires_at is not None
            and record.retention_expires_at.astimezone(UTC) <= now
        ):
            raise HistoryEntryNotFoundError()
        if record.replay_query is not None:
            replay = SearchQuery.model_validate(record.replay_query)
        elif record.keyword:
            replay = SearchQuery(
                provider="toolzerhub",
                country=record.country or "VN",
                keyword=record.keyword,
                mode=record.mode,
                exact_match=record.mode == "exact",
                publisher_platforms=list(record.publisher_platforms) or None,
            )
        else:
            raise HistoryInvalidQueryError()
        if local_search_service is not None:
            local_query = LocalSearchQuery.from_search_query(replay)
            resp = await local_search_service.search(
                local_query, execution_mode=execution_mode or "local_only"
            )
            return HistoryRerunResult(
                history_entry=_to_item(record),
                replayed_query=replay,
                search_source="local_search",
                response=resp,
            )
        if local_first_orchestrator is not None:
            local_query = LocalSearchQuery.from_search_query(replay)
            req = LocalFirstSearchRequest(
                query=local_query,
                execution_mode=execution_mode,
                upstream_access=upstream_access or UpstreamAccessContext(),
            )
            resp = await local_first_orchestrator.search(req)
            return HistoryRerunResult(
                history_entry=_to_item(record),
                replayed_query=replay,
                search_source="local_first",
                response=resp,
            )
        assert search_service is not None
        gw_resp = await search_service.search(replay)
        return HistoryRerunResult(
            history_entry=_to_item(record),
            replayed_query=replay,
            search_source="search_service",
            response=gw_resp,
        )

    async def delete_entry(self, actor: UserWorkspaceContext, history_id: UUID) -> bool:
        return await self._repository.delete_for_owner(
            history_id=history_id, tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )

    async def clear_history(self, actor: UserWorkspaceContext) -> int:
        return await self._repository.clear_for_owner(
            tenant_id=actor.tenant_id, owner_user_id=actor.user_id
        )

    async def purge_expired(self) -> int:
        return await self._repository.purge_expired(
            evaluated_at=self._clock().astimezone(UTC)
        )
