
from backend.app.services.discovery.winning import product_group_key
from backend.app.services.matching.schemas import ProductProfile


def test_product_group_key_requires_verified_attributes_not_caption_only():
    assert product_group_key(ProductProfile(name="Dép nam", texts=("Dép nam",))) is None
    key_one = product_group_key(ProductProfile(name="Dép nam", brand="Brand", model="D-1", category="footwear"))
    key_two = product_group_key(ProductProfile(name="Dép nam", brand="Brand", model="D-1", category="footwear"))
    different = product_group_key(ProductProfile(name="Dép nam", brand="Other", model="D-1", category="footwear"))
    assert key_one is not None and key_one == key_two and key_one != different


def test_product_group_key_prefers_explicit_brand_model_identity():
    first = ProductProfile(name="Model X", brand="Brand", model="X", category="device")
    second = ProductProfile(name="Different Caption", brand="Brand", model="X", category="other")
    assert product_group_key(first) == product_group_key(second)
