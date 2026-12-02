from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError as PydanticValidationError

from backend.app.services.analytics import (
    DomainAnalyzerService,
    DomainNotFoundError,
    ExcludedDomainError,
    FanpageAnalyzerService,
    FanpageNotFoundError,
    InvalidDomainInputError,
    InvalidFanpageQueryError,
    RelatedAdsService,
    parse_fanpage_lookup_input,
)
from backend.app.services.collector.deduplication import normalize_product_domain
from backend.app.services.search.local_schemas import LocalSearchFilters
from backend.app.utils.domain_normalization import (
    inspect_domain_or_url_input,
    normalize_domain_search_fragment,
    parse_domain_or_url_input,
    resolve_registrable_domain,
)

_T0 = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("raw", "expected_hostname", "expected_canonical", "expected_registrable", "is_sub"),
    [
        ("example.com", "example.com", "example.com", "example.com", False),
        ("www.Brand.com.vn", "www.brand.com.vn", "brand.com.vn", "brand.com.vn", False),
        ("https://SHOP.BRAND.COM.VN/item?utm_source=fb&fbclid=xyz#top", "shop.brand.com.vn", "shop.brand.com.vn", "brand.com.vn", True),
        ("http://www.shop.brand.co.uk:8443/p?gclid=1", "www.shop.brand.co.uk", "shop.brand.co.uk", "brand.co.uk", True),
        ("outlet.co.uk", "outlet.co.uk", "outlet.co.uk", "outlet.co.uk", False),
        ("store.com.au", "store.com.au", "store.com.au", "store.com.au", False),
        ("https://đồgỗ.vn/san-pham?ref=meta", "xn--g-kia869tra.vn", "xn--g-kia869tra.vn", "xn--g-kia869tra.vn", False),
        ("city.kawasaki.jp", "city.kawasaki.jp", "city.kawasaki.jp", "city.kawasaki.jp", False),
    ],
)
def test_domain_normalization_handles_psl_www_idna_and_tracking_queries(
    raw: str,
    expected_hostname: str,
    expected_canonical: str,
    expected_registrable: str,
    is_sub: bool,
):
    parsed = parse_domain_or_url_input(raw)
    assert parsed is not None
    assert parsed.hostname == expected_hostname
    assert parsed.canonical_hostname == expected_canonical
    assert parsed.registrable_domain == expected_registrable
    assert parsed.is_subdomain is is_sub
    if "://" in raw:
        assert parsed.normalized_url is not None
        assert "?" not in parsed.normalized_url
        assert "fbclid" not in parsed.normalized_url


@pytest.mark.parametrize(
    ("raw", "expected_reason"),
    [
        ("https://www.facebook.com/ShopName", "excluded_domain"),
        ("l.facebook.com", "excluded_domain"),
        ("https://instagram.com/brand", "excluded_domain"),
        ("l.instagram.com", "excluded_domain"),
        ("https://bit.ly/abc123", "excluded_domain"),
        ("https://t.co/xyz", "excluded_domain"),
        ("tinyurl.com", "excluded_domain"),
        ("track.myshop.vn", "excluded_domain"),
        ("redirect.brand.com.vn", "excluded_domain"),
        ("https://youtube.com/watch?v=1", "excluded_domain"),
        ("com.vn", "public_suffix_only"),
        ("co.uk", "public_suffix_only"),
        ("javascript:alert(1)", "invalid_url"),
        ("ftp://shop.brand.com.vn/file", "invalid_url"),
        ("https://user:pass@shop.brand.com.vn/", "unsafe_url"),
        ("https://127.0.0.1/admin", "ip_address"),
        ("http://localhost:8080/", "invalid_hostname"),
        ("not-a-domain", "invalid_hostname"),
        ("", "empty"),
    ],
)
def test_domain_normalization_rejects_excluded_social_tracking_and_invalid_inputs(
    raw: str, expected_reason: str
):
    target, reason = inspect_domain_or_url_input(raw)
    assert target is None
    assert reason == expected_reason
    if "://" in raw:
        assert normalize_product_domain(raw) is None


def test_psl_and_fuzzy_fragment_helpers():
    assert resolve_registrable_domain("shop.brand.com.vn") == "brand.com.vn"
    assert resolve_registrable_domain("a.b.city.kawasaki.jp") == "city.kawasaki.jp"
    assert resolve_registrable_domain("sub.ward.kawasaki.jp") == "sub.ward.kawasaki.jp"
    assert resolve_registrable_domain("com.vn") is None

    assert normalize_domain_search_fragment("  BrandVN  ") == "brandvn"
    assert normalize_domain_search_fragment("đồgỗ") == "xn--g-kia869tra"
    assert normalize_domain_search_fragment("ab") is None
    assert normalize_domain_search_fragment("https://brand.vn") is None
    assert normalize_domain_search_fragment("facebook.com") is None
    assert normalize_domain_search_fragment("bit.ly") is None


def test_fanpage_parser_handles_ids_urls_vietnamese_and_rejects_redirects():
    # Leading-zero Page ID stays string.
    leading_zero = parse_fanpage_lookup_input("00012345")
    assert leading_zero.page_id_hint == "00012345"

    p_profile = parse_fanpage_lookup_input(
        "https://m.facebook.com/profile.php?id=100064839201234&ref=ad"
    )
    assert p_profile.page_id_hint == "100064839201234"
    assert p_profile.is_url_input is True

    p_pages = parse_fanpage_lookup_input(
        "https://www.facebook.com/pages/Giay-Nam-Ha-Noi/100064839201234"
    )
    assert p_pages.page_id_hint == "100064839201234"
    assert p_pages.name_query_normalized == "giay nam ha noi"

    p_lib = parse_fanpage_lookup_input(
        "https://www.facebook.com/ads/library/?active_status=all&view_all_page_id=100064839201234"
    )
    assert p_lib.page_id_hint == "100064839201234"

    p_slug = parse_fanpage_lookup_input("https://www.facebook.com/ShopThoiTrangVN/")
    assert p_slug.page_id_hint is None
    assert "https://www.facebook.com/ShopThoiTrangVN/" in p_slug.candidate_urls
    assert p_slug.name_query_normalized == "shopthoitrangvn"

    p_vn = parse_fanpage_lookup_input("  Đồ Gỗ Mỹ Nghệ ĐẸP  ")
    assert p_vn.name_query_normalized == "do go my nghe dep"

    for bad in (
        "",
        "   ",
        "https://www.facebook.com/l.php?u=https://evil.test",
        "https://evil.example/facebook_page",
        "javascript:alert(1)",
    ):
        with pytest.raises(InvalidFanpageQueryError):
            parse_fanpage_lookup_input(bad)


def test_local_search_filters_domain_exact_fuzzy_and_page_name_validation():
    f_exact = LocalSearchFilters(domain="https://WWW.Shop.Brand.COM.VN/p?utm_source=1")
    assert f_exact.domain == "shop.brand.com.vn"
    assert f_exact.domain_match_mode == "exact"

    f_fuzzy = LocalSearchFilters(domain="đồgỗ", domain_match_mode="fuzzy")
    assert f_fuzzy.domain == "xn--g-kia869tra"

    f_page = LocalSearchFilters(page_name="Giày Nam HN")
    assert f_page.page_name == "Giày Nam HN"

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(domain="https://facebook.com/shop")

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(domain="bit.ly")

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(domain="com.vn")

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(domain="ab", domain_match_mode="fuzzy")

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(domain="brand.vn", verified_domain="brand.vn")

    with pytest.raises(PydanticValidationError):
        LocalSearchFilters(fanpage_name="A", page_name="A")


@pytest.mark.asyncio
async def test_services_fail_closed_with_empty_policy_without_network(monkeypatch):
    def _fail_connect(*args, **kwargs):
        raise AssertionError("No network calls permitted in analytics services")

    import socket

    monkeypatch.setattr(socket.socket, "connect", _fail_connect)

    fp_svc = FanpageAnalyzerService(clock=lambda: _T0)
    dom_svc = DomainAnalyzerService(clock=lambda: _T0)
    rel_svc = RelatedAdsService(clock=lambda: _T0)

    fp_page = await fp_svc.search_fanpages("giay")
    assert fp_page.items == [] and fp_page.returned_count == 0
    with pytest.raises(FanpageNotFoundError):
        await fp_svc.get_fanpage("100001")

    dom_page = await dom_svc.search_domains("brand.com.vn")
    assert dom_page.items == [] and dom_page.returned_count == 0
    with pytest.raises(DomainNotFoundError):
        await dom_svc.analyze_domain("brand.com.vn")
    with pytest.raises(ExcludedDomainError):
        await dom_svc.analyze_domain("https://l.facebook.com/l.php?u=https://x.vn")
    with pytest.raises(InvalidDomainInputError):
        await dom_svc.analyze_domain("not-valid")

    rel_fp = await rel_svc.related_by_fanpage(page_id="100001")
    assert rel_fp.items == [] and rel_fp.returned_count == 0 and rel_fp.upstream_attempted is False
    rel_dom = await rel_svc.related_by_domain(domain="brand.com.vn")
    assert rel_dom.items == [] and rel_dom.gateway_requests_made == 0
    rel_grp = await rel_svc.related_by_creative_group(creative_group_id=uuid4())
    assert rel_grp.items == []
