from __future__ import annotations

import unicodedata
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError as PydanticValidationError

from backend.app.core.config import Settings
from backend.app.repositories.ad_search import (
    LocalAdSearchRow,
    LocalSortDirection,
    LocalSortField,
)
from backend.app.schemas.search import SearchQuery
from backend.app.services.collector.policy import SourcePolicyRegistry
from backend.app.services.matching import ProductProfileNormalizer
from backend.app.services.search import (
    InvalidPaginationError,
    LocalSearchDisabledError,
    LocalSearchFilters,
    LocalSearchQuery,
    LocalSearchService,
    UnsupportedFilterError,
    UnsupportedSortError,
)
from backend.app.services.search.pagination import (
    decode_and_validate_local_cursor,
    encode_local_cursor,
    local_query_fingerprint,
)
from backend.app.services.search.relevance import normalize_text
from backend.app.utils.text_normalization import normalize_search_text
from tests.fixtures.local_search import make_local_search_ad, make_local_search_settings


def test_local_search_settings_defaults_and_validation():
    defaults = Settings(_env_file=None)
    assert defaults.local_search_enabled is True
    assert defaults.local_search_default_mode == "local_only"
    assert defaults.local_search_min_results == 10
    assert defaults.local_search_freshness_seconds == 86400
    assert defaults.local_search_max_page_size == 100
    assert defaults.local_search_max_upstream_pages == 1

    normalized = Settings(_env_file=None, local_search_default_mode="  AUTO ")
    assert normalized.local_search_default_mode == "auto"

    for invalid in (
        {"local_search_default_mode": "invalid_mode"},
        {"local_search_min_results": 0},
        {"local_search_min_results": 101},
        {"local_search_freshness_seconds": 0},
        {"local_search_max_page_size": 0},
        {"local_search_max_page_size": 101},
        {"local_search_max_upstream_pages": 0},
        {"local_search_max_upstream_pages": 4},
    ):
        with pytest.raises(PydanticValidationError):
            Settings(_env_file=None, **invalid)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Dép nam", "dep nam"),
        ("dep nam", "dep nam"),
        ("DÉP NAM", "dep nam"),
        (unicodedata.normalize("NFD", "Dép nam"), "dep nam"),
        (unicodedata.normalize("NFC", "Dép nam"), "dep nam"),
        ("Đèn ngủ ĐẸP", "den ngu dep"),
        ("  Dép   nam   quai   ngang  ", "dep nam quai ngang"),
        ("Thịt trâu gác bếp", "thit trau gac bep"),
    ],
)
def test_vietnamese_normalization_matches_across_nfc_nfd_d_stroke_and_spaces(
    raw: str, expected: str
):
    assert normalize_search_text(raw) == expected
    assert normalize_text(raw) == expected


@pytest.mark.parametrize(
    "deferred_field",
    [
        "estimated_spend_min",
        "estimated_spend_max",
        "estimated_reach_min",
        "estimated_reach_max",
    ],
)
def test_deferred_metric_filters_fail_explicitly_never_silently_ignored(
    deferred_field: str,
):
    payload: dict[str, Any] = {deferred_field: 5}
    with pytest.raises(UnsupportedFilterError) as error:
        LocalSearchFilters(**payload)
    assert error.value.field == deferred_field


def test_scoring_filter_and_sort_contracts():
    valid = LocalSearchFilters(
        burst_index_min=10.5,
        burst_index_max=95.0,
        scaling_score_min=20.0,
        scaling_score_max=99.5,
    )
    assert valid.burst_index_min == 10.5
    assert valid.burst_index_max == 95.0
    assert valid.scaling_score_min == 20.0
    assert valid.scaling_score_max == 99.5

    for sort_field in ("burst_index", "scaling_score"):
        q = LocalSearchQuery(sort_by=sort_field)
        assert q.resolved_sort_by == sort_field

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(burst_index_min=80.0, burst_index_max=20.0)

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(scaling_score_min=75.0, scaling_score_max=25.0)

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(burst_index_min=-1.0)

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(scaling_score_max=101.0)


def test_duplicate_filter_and_sort_contracts():
    from uuid import uuid4

    gid = uuid4()
    valid = LocalSearchFilters(
        duplicate_count_min=1,
        duplicate_count_max=10,
        similar_creative_count_min=0,
        similar_creative_count_max=5,
        creative_group_id=gid,
    )
    assert valid.duplicate_count_min == 1
    assert valid.duplicate_count_max == 10
    assert valid.similar_creative_count_min == 0
    assert valid.similar_creative_count_max == 5
    assert valid.creative_group_id == gid

    for sort_field in ("duplicate_count", "similar_creative_count"):
        q = LocalSearchQuery(sort_by=sort_field)
        assert q.resolved_sort_by == sort_field

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(duplicate_count_min=5, duplicate_count_max=2)

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(similar_creative_count_min=4, similar_creative_count_max=1)


def test_filter_and_query_validation_rejects_invalid_combinations():
    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(unknown_field="x")  # type: ignore[call-arg]

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(
            start_date_from=date(2026, 12, 2), start_date_to=date(2026, 12, 1)
        )

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(
            end_date_from=date(2026, 12, 2), end_date_to=date(2026, 12, 1)
        )

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(min_running_days=10, max_running_days=5)

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(active_status="active", statuses=["unknown"])

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(verified_domain="https://shop.example.com/path")

    with pytest.raises(UnsupportedSortError):
        LocalSearchQuery(keyword=None, sort_by="relevance")

    with pytest.raises(UnsupportedSortError):
        LocalSearchQuery(keyword="dep", sort_by="estimated_spend")

    with pytest.raises(PydanticValidationError):
        LocalSearchQuery(keyword="!!!")


def test_local_search_ad_is_compatible_with_shared_search_and_matching():
    shared = SearchQuery(keyword="Dép nam", country="VN", mode="product", page_size=10)
    local_query = LocalSearchQuery.from_search_query(shared)
    assert local_query.keyword == "Dép nam"
    assert local_query.mode == "product"
    assert local_query.filters.country == "VN"
    assert local_query.resolved_sort_by == "relevance"

    ad = make_local_search_ad()
    candidate = ProductProfileNormalizer.from_ad(ad)
    assert candidate.provider == ad.provider
    assert candidate.library_id == ad.library_id
    assert candidate.profile.texts


@pytest.mark.parametrize(
    ("sort_by", "sort_direction", "is_null"),
    [
        ("relevance", "desc", False),
        ("start_date", "desc", False),
        ("start_date", "asc", True),
        ("running_days", "desc", False),
        ("running_days", "asc", True),
        ("first_seen_at", "desc", False),
        ("last_seen_at", "asc", False),
        ("burst_index", "desc", False),
        ("burst_index", "asc", True),
        ("scaling_score", "desc", False),
        ("scaling_score", "asc", True),
    ],
)
def test_local_cursor_roundtrip_and_mismatch_rejection(
    sort_by: LocalSortField,
    sort_direction: LocalSortDirection,
    is_null: bool,
):
    now = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    query = LocalSearchQuery(
        keyword="Dép nam" if sort_by == "relevance" else None,
        sort_by=sort_by,
        sort_direction=sort_direction,
    )
    fp = local_query_fingerprint(query)
    row = LocalAdSearchRow(
        id=uuid4(),
        platform="meta",
        library_id="100001",
        page_id="200001",
        page_name="Shop Test",
        page_url=None,
        title="Dép nam",
        body="Body",
        description=None,
        cta=None,
        landing_url=None,
        status="active",
        start_date=None if is_null else date(2026, 11, 25),
        end_date=None,
        publisher_platforms=("facebook",),
        country_code="VN",
        language="vi",
        category=None,
        impressions_min=None,
        impressions_max=None,
        first_seen_at=now,
        last_seen_at=now,
        running_days=None if is_null else 8,
        running_days_basis=None if is_null else "start_to_last_seen",
        running_days_cutoff=None if is_null else date(2026, 12, 2),
        relevance_bp=750_000 if sort_by == "relevance" else None,
        burst_index=None if is_null else 72.5,
        scaling_score=None if is_null else 81.25,
    )
    cursor = encode_local_cursor(
        row, fingerprint=fp, sort_by=sort_by, sort_direction=sort_direction
    )
    decoded = decode_and_validate_local_cursor(
        cursor, expected_fingerprint=fp, sort_by=sort_by, sort_direction=sort_direction
    )
    assert decoded.id == row.id
    assert decoded.is_primary_null is is_null

    # Mismatched query fingerprint, sort direction, Gateway cursor, or garbage fail.
    wrong_fp = local_query_fingerprint(
        LocalSearchQuery(keyword="Áo khoác", sort_by=sort_by, sort_direction=sort_direction)
    )
    for bad_cursor in (cursor, "gateway-opaque-cursor-123", "local.v1.not-base64", "local.v1."):
        target_fp = wrong_fp if bad_cursor == cursor else fp
        with pytest.raises(InvalidPaginationError):
            decode_and_validate_local_cursor(
                bad_cursor,
                expected_fingerprint=target_fp,
                sort_by=sort_by,
                sort_direction=sort_direction,
            )


@pytest.mark.asyncio
async def test_local_search_service_enforces_disabled_page_size_and_fail_closed_policy():
    disabled = LocalSearchService(
        settings=make_local_search_settings(local_search_enabled=False),
        policy_registry=SourcePolicyRegistry(),
    )
    with pytest.raises(LocalSearchDisabledError):
        await disabled.search(LocalSearchQuery(keyword="Dép nam"))

    bounded = LocalSearchService(
        settings=make_local_search_settings(local_search_max_page_size=10),
        policy_registry=SourcePolicyRegistry(),
    )
    with pytest.raises(UnsupportedFilterError) as error:
        await bounded.search(LocalSearchQuery(keyword="Dép nam", page_size=11))
    assert error.value.field == "page_size"

    # Empty SourcePolicyRegistry fails closed without opening a DB session.
    called = False

    def fail_if_db_opened():
        nonlocal called
        called = True
        raise AssertionError("DB session should not open when no providers are storable")

    fail_closed = LocalSearchService(
        settings=make_local_search_settings(),
        policy_registry=SourcePolicyRegistry(),
        session_factory=fail_if_db_opened,  # type: ignore[arg-type]
    )
    result = await fail_closed.search(LocalSearchQuery(keyword="Dép nam"))
    assert not called
    assert result.returned_count == 0
    assert result.items == []
    assert result.freshness_status == "empty"
    assert result.coverage_status == "empty"
    assert result.last_observed_at is None
    assert result.gateway_cache_state is None
