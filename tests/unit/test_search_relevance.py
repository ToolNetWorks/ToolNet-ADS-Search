import unicodedata

import pytest

from backend.app.providers.gateway.schemas import NormalizedAd
from backend.app.services.search.relevance import (
    matches_exact_phrase,
    matches_product,
    normalize_text,
    product_match_tier,
    rank_ads,
    score_ad,
)


def ad(title=None, body=None, library_id="1"):
    return NormalizedAd(provider="toolzerhub", library_id=library_id, page_id="2", title=title, body=body)


@pytest.mark.parametrize("text", [
    "ĐIỆN THOẠI", "điện thoại", "dien thoai",
    unicodedata.normalize("NFD", "Điện thoại"), "  Điện—thoại! ",
])
def test_vietnamese_unicode_and_accents_normalize_equally(text):
    assert normalize_text(text) == "dien thoai"


@pytest.mark.parametrize("text,expected", [
    ("MÁY SẤY giá tốt", True), ("may say", True), ("máy, sấy", True),
    ("máy mới sấy", False), ("máy sấyabc", False), ("sấy máy", False),
])
def test_exact_phrase_uses_token_boundaries_and_word_order(text, expected):
    assert matches_exact_phrase(ad(title=text), "may say") is expected


def test_exact_phrase_does_not_join_title_and_body():
    assert not matches_exact_phrase(ad(title="máy", body="sấy"), "may say")


def test_title_matching_ranks_above_body_then_partial_then_unrelated():
    items = [
        ad(title="khác", library_id="1"),
        ad(body="máy", library_id="2"),
        ad(body="máy sấy", library_id="3"),
        ad(title="máy sấy", library_id="4"),
    ]
    ranked = rank_ads(items, "may say", "keyword")
    assert [item.library_id for item in ranked] == ["4", "3", "2", "1"]
    assert ranked[-1].relevance.total == 0


def test_exact_phrase_bonus_distinguishes_same_tokens():
    assert score_ad(ad(title="máy sấy"), "may say").total > score_ad(ad(title="sấy máy"), "may say").total


def test_scores_do_not_depend_on_keyword_stuffing_or_performance_metrics():
    first = ad(title="máy sấy", body="máy sấy")
    stuffed = ad(title="máy sấy " * 100, body="máy sấy " * 100)
    assert score_ad(first, "may say") == score_ad(stuffed, "may say")
    with_impressions = NormalizedAd.model_validate({**first.model_dump(), "impressions": {"lower": 1000000, "upper": None}})
    assert score_ad(first, "may say") == score_ad(with_impressions, "may say")


def test_stable_ties_keep_gateway_order():
    ranked = rank_ads([ad(library_id="3"), ad(library_id="1")], "test", "keyword")
    assert [item.library_id for item in ranked] == ["3", "1"]


@pytest.mark.parametrize("mode", ["keyword", "product", "exact"])
def test_score_components_sum_to_total_within_bounds(mode):
    score = score_ad(ad(title="điện thoại", body="điện thoại"), "dien thoai", mode)
    assert score.total == 100
    assert score.total == sum([score.product_match, score.title_match, score.body_match, score.exact_phrase])


def test_empty_or_punctuation_query_never_gets_a_phrase_bonus():
    assert score_ad(ad(title="máy sấy"), "!!!").total == 0
    assert not matches_exact_phrase(ad(title="máy sấy"), "")


@pytest.mark.parametrize("query,other", [("dép", "đẹp"), ("bán", "bàn"), ("sữa", "sửa"), ("đá", "da")])
def test_accented_query_distinguishes_vietnamese_words(query, other):
    assert score_ad(ad(title=query), query).total > 0
    assert score_ad(ad(title=other), query).total == 0
    assert not matches_exact_phrase(ad(title=other), query)
    assert matches_exact_phrase(ad(title=unicodedata.normalize("NFD", query)), query)


def test_product_match_rejects_late_accessory_mention():
    cleaner = ad(title="Bột tẩy trắng", body="Bột tẩy trắng quần áo. " * 12 + "Dùng cho giày dép")
    assert not matches_product(cleaner, "dép")
    assert matches_product(ad(body="Dép nam êm chân, giá tốt"), "dép")


@pytest.mark.parametrize("query", ["Váy body nữ", "vay body nu"])
def test_featured_product_can_have_a_qualifier_later_in_the_copy(query):
    copy = "Link mua váy body. " + "Có nhiều màu để chọn. " * 12
    assert matches_product(ad(body=copy + "Bộ sưu tập thời trang nữ."), query)
    assert not matches_product(ad(body=copy), query)


def test_late_outfit_suggestion_does_not_make_a_bag_a_dress():
    copy = "Túi xách nữ. " + "Mẫu túi mới về cửa hàng. " * 12
    assert not matches_product(ad(body=copy + "Có thể phối với váy body."), "Váy body nữ")

@pytest.mark.parametrize("title,body,tier", [
    ("Thời trang nữ", "Váy body dự tiệc", 2),
    ("Thời trang nữ", "Bộ sưu tập mới.\n\nT-Mie https://example.com/dam\nĐầm ôm khoe body", 1),
    ("Túi nữ", "Chiếc túi phối với váy body khi xuống phố", 0),
    ("Thời trang nữ", "Áo thun ôm body", 0),
    ("Thời trang nữ", "Đầm suông thoải mái", 0),
])
def test_fitted_dress_requires_a_product_offer(title, body, tier):
    item = ad(title, body)
    assert product_match_tier(item, "Váy body nữ") == tier
    assert not matches_exact_phrase(item, "Váy body nữ")


@pytest.mark.parametrize("query", ["Ví da", "vi da", "Bóp da"])
@pytest.mark.parametrize(("copy", "match"), [
    ("Ví nam da bò thật", True),
    ("Bóp da mềm có ngăn đựng thẻ", True),
    ("Vi bang da khac ten", True),
    ("Vì da nhạy cảm nên chọn kem dịu nhẹ", False),
    ("Ví điện tử hoàn tiền khi mua kem dưỡng da", False),
    ("Shopee Flash Sale - ốp điện thoại", False),
    ("Dây lưng tặng kèm ví da", False),
])
def test_product_noun_and_material_must_describe_the_same_offer(query, copy, match):
    assert matches_product(ad(body=copy), query) is match


def test_synonym_expansion_preserves_product_attributes_and_exact_search():
    assert matches_product(ad(title="Balo mini"), "Ba lô mini")
    assert not matches_product(ad(title="Balo mini"), "Ba lô chống nước")
    assert not matches_exact_phrase(ad(title="Bóp da"), "Ví da")


@pytest.mark.parametrize("query", ["Áo Thun", "ao thun"])
@pytest.mark.parametrize("copy", [
    "JEANS BAGGY! Chỉ cần một chiếc quần baggy phối cùng áo thun đơn giản là có outfit đẹp.",
    "Quần jeans nam. Dễ phối đồ – Kết hợp cùng áo Polo, sơ mi, áo thun đều đẹp.",
    "Quần flannel cao cấp. Mix cùng áo thun basic hay croptop.",
    "Quần jeans tặng kèm áo thun cotton.",
])
def test_styling_and_gift_mentions_do_not_make_a_shirt_the_offered_product(query, copy):
    assert not matches_product(ad(body=copy), query)


@pytest.mark.parametrize("copy", [
    "Áo thun dài tay. Phối cùng quần jeans rất đẹp.",
    "SET 3 MÓN ÁO QUẦN CỘT TÓC.\nGồm Áo thun dài tay cotton, Quần dài flannel và dây buộc tóc.",
    "Phối cùng quần jeans.\nÁo thun cotton đang bán, inbox đặt hàng.",
])
def test_shirts_offered_individually_or_in_a_set_remain_relevant(copy):
    assert matches_product(ad(body=copy), "Áo Thun")


def test_offered_title_survives_an_incidental_body_mention():
    assert matches_product(ad(title="Áo Thun Cao Cấp", body="Áo polo cotton sang trọng"), "Áo Thun")


@pytest.mark.parametrize(("query", "copy"), [
    ("Ví da", "Túi xách đựng vừa một chiếc ví da cùng nhiều đồ dùng."),
    ("Váy body nữ", "Túi nữ kết hợp cùng váy body khi đi chơi."),
    ("Váy body nữ", "Túi nữ mix cùng váy body khi đi chơi."),
])
def test_incidental_offer_guard_is_shared_with_named_product_families(query, copy):
    assert not matches_product(ad(body=copy), query)
