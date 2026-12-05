from datetime import UTC, datetime
from decimal import Decimal

import pytest

from backend.app.models._types import OBSERVATION_METADATA_KEYS, safe_source_metadata
from backend.app.schemas.ads import NormalizedAd
from backend.app.services.analytics.estimation.normalization import (
    normalize_metric_evidence,
)
from backend.app.services.collector.deduplication import prepare_batch
from backend.app.services.collector.transparency import (
    source_reach_evidence,
    transparency_for_storage,
)
from tests.fixtures.collector import make_normalized_ad, make_storable_policy


def test_optional_transparency_preserves_legacy_normalized_response():
    ad = NormalizedAd(provider="toolzerhub", library_id="29359699450323156")
    assert ad.eu_total_reach is None
    assert ad.ad_variant_count is None
    assert ad.active_duration_seconds is None
    assert ad.publisher_platforms == []


def test_transparency_metadata_preserves_suppressed_demographic_cells():
    facts = {"eu_total_reach": 78, "age_country_gender_reach_breakdown": [{"country": "BG", "age_gender_breakdowns": [{"age_range": "18-24", "male": 1, "female": None}]}]}
    result = safe_source_metadata({"ad_transparency": facts}, allowed_keys=OBSERVATION_METADATA_KEYS)
    assert result["ad_transparency"] == facts


def test_source_reach_enters_estimation_as_eu_estimate_without_invented_period():
    ad = NormalizedAd(provider="toolzerhub", library_id="29359699450323156", eu_total_reach=78)
    evidence = source_reach_evidence(ad, platform="meta", observed_at=datetime.now(UTC))
    metric, = normalize_metric_evidence(evidence)
    assert metric.metric_scope.geographic_scope == "region:EU"
    assert not metric.metric_scope.is_comparable
    assert metric.metric_classification == "SOURCE_ESTIMATED"
    assert metric.metric_name == "eu_total_reach"


def test_nested_variant_media_obeys_the_existing_storage_grant():
    ad = NormalizedAd(provider="toolzerhub", library_id="29359699450323156", creative_variants=[{"media": [{"type": "image", "url": "https://example.com/creative.jpg"}]}])
    facts = transparency_for_storage(ad, make_storable_policy(allow_creative_urls=False))
    assert facts["creative_variants"][0]["media"][0]["url"] is None


def test_regional_reach_survives_storage_without_null_fields_erasing_it():
    ad = NormalizedAd(
        provider="meta_official", library_id="2247448109525859",
        eu_total_reach=39, uk_total_reach=6,
        regional_audience=[{"scope": "EU", "total_reach": 39}, {"scope": "UK", "total_reach": 6}],
    )
    facts = transparency_for_storage(ad, make_storable_policy())
    assert facts["eu_total_reach"] == 39 and facts["uk_total_reach"] == 6
    assert [entry["scope"] for entry in facts["regional_audience"]] == ["EU", "UK"]
    assert "global_reach" not in facts and "spend" not in facts and "impressions" not in facts


def test_cache_ingestion_keeps_source_timestamp_and_transparency():
    ad = make_normalized_ad()
    ad = ad.model_copy(update={"eu_total_reach": 78, "observed_at": "2026-12-03T01:30:00+00:00"})
    result = prepare_batch([ad], provider=ad.provider, platform="meta", operation="ad_details_enrichment",
                           policy=make_storable_policy(), default_country_code=None, cache_state="hit",
                           response_received_at=datetime(2026, 12, 3, 2, tzinfo=UTC), source_observed_at=None)
    record = result.ads[0]
    assert record.observation.source_metadata["ad_transparency"]["eu_total_reach"] == 78
    assert record.observed_at == datetime(2026, 12, 3, 1, 30, tzinfo=UTC)
    assert record.metric_evidence[0].metric_scope.geographic_scope == "region:EU"


@pytest.mark.parametrize(("unit", "scope", "value", "expected"), [
    ("percent", "country:VN", 2.5, Decimal("0.025")),
    ("fraction", "VN", 0, Decimal(0)),
    (None, "VN", 0.5, None),
    ("percent", "region:EU", 2.5, None),
    ("fraction", "VN", 5, None),
])
def test_gateway_ctr_requires_compatible_units_and_geography(unit, scope, value, expected):
    from backend.app.services.collector.source_metrics import (
        build_source_metric_evidence,
    )

    ad = NormalizedAd(provider="toolzerhub", library_id="12345", clicks=10, ctr=value,
                      field_provenance={"ctr": {"metric_scope": scope, "rate_unit": unit},
                                        "clicks": {"metric_scope": "country:VN"}})
    bundle = build_source_metric_evidence(ad, platform="meta", country_code="VN", start_date=None,
                                          end_date=None, observed_at=datetime.now(UTC))
    assert bundle.ctr_min == bundle.ctr_max == expected
    assert bundle.clicks_min == 10
