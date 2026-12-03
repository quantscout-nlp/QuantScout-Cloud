from shopping_agent import Deal, normalize_upc
from shopping_agent import compare_at_price, dedupe, evaluate, round_price


def barbie(**kw):
    base = dict(source="t", retailer="Walmart", title="Barbie Dreamhouse Playset", price=49.0, list_price=99.0,
                brand="Barbie", category="dolls", upc="887961000012", ebay_price=109.0, ebay_count=40,
                ebay_kind="sold", amazon_price=119.0, sales_rank=2400)
    base.update(kw)
    return Deal(**base)


def test_profit_math_matches_hand_calculation(cfg):
    d = evaluate(barbie(), cfg)
    # resale = min(109,119) * 0.97 = 105.73 ; sell = 105.73 * 0.97 -> 102.99
    assert d.resale_price == 105.73 and d.sell_price == 102.99
    assert d.fees == 3.29          # 102.99 * 2.9% + 0.30
    assert d.tax == 3.43           # 49 * 7%
    assert d.shipping == 7.0       # 'toy' kind estimate
    assert d.profit == 40.27       # 102.99 - 49 - 3.43 - 3.29 - 7
    assert d.roi == round(40.27 / (49 + 3.43), 4)
    assert d.status == "APPROVABLE" and "BRAND_CAUTION" in d.flags


def test_low_roi_and_profit_are_rejected(cfg):
    d = evaluate(barbie(price=95.0, list_price=140.0), cfg)
    assert d.status == "REJECTED"
    assert any(r.startswith("ROI_UNDER") for r in d.reasons)


def test_out_of_stock_and_restricted_brand_rejected(cfg):
    cfg.data["safety"]["restricted_brands"] = ["barbie"]
    d = evaluate(barbie(in_stock=False), cfg)
    assert {"OUT_OF_STOCK", "RESTRICTED_BRAND"} <= set(d.reasons)


def test_shallow_discount_rejected(cfg):
    assert "DISCOUNT_UNDER_15%" in evaluate(barbie(list_price=52.0), cfg).reasons


def test_no_market_data_is_review_not_approved(cfg):
    d = evaluate(barbie(ebay_price=None, amazon_price=None), cfg)
    assert d.status == "REVIEW" and d.profit is None and "NO_MARKET_DATA" in d.flags


def test_sneaker_brand_flagged_for_sourcing(cfg):
    d = evaluate(Deal(source="t", retailer="x", title="Air Max", price=50, brand="Nike", category="sneakers", ebay_price=120), cfg)
    assert "VERIFY_SOURCING" in d.flags


def test_resale_basis_ebay(cfg):
    cfg.data["scoring"]["resale_basis"] = "ebay"
    assert evaluate(barbie(), cfg).resale_price == round(109 * 0.97, 2)


def test_dedupe_by_upc_keeps_cheapest_and_ignores_leading_zero():
    a, b = barbie(retailer="Target", price=62.0), barbie(upc="0887961000012")
    kept = dedupe([a, b])
    assert len(kept) == 1 and kept[0].price == 49.0
    assert normalize_upc("0887961000012") == normalize_upc("887961000012")


def test_dedupe_by_title_when_no_upc():
    a = barbie(upc="", title="Men's Fleece Hoodie Black", price=20)
    b = barbie(upc="", title="Black Fleece Hoodie Mens", price=15)
    assert [d.price for d in dedupe([a, b])] == [15]


def test_distinct_products_not_merged():
    assert len(dedupe([barbie(), barbie(upc="111111111111", title="Other")])) == 2


def test_compare_at_off_by_default_and_never_below_price(cfg):
    d = evaluate(barbie(), cfg)
    assert compare_at_price(d, cfg) is None
    cfg.data["pricing"]["compare_at_mode"] = "retail_list"
    assert compare_at_price(d, cfg) is None      # retail list 99 is below our 102.99 price: no fake 'was' price
    d.list_price = 150
    assert compare_at_price(d, cfg) == 150.0
    d.sell_price = 160
    assert compare_at_price(d, cfg) is None


def test_round_price():
    assert round_price(102.56, True) == 102.99 and round_price(10.2, False) == 10.2


def test_dedupe_prefers_in_stock_offer_even_if_pricier():
    cheap_oos, pricey = barbie(retailer="Target", price=40.0, in_stock=False), barbie(price=49.0)
    for order in ([cheap_oos, pricey], [pricey, cheap_oos]):
        kept = dedupe(order)
        assert len(kept) == 1 and kept[0].in_stock and kept[0].price == 49.0
    both_out = dedupe([barbie(price=55.0, in_stock=False), barbie(retailer="Target", price=40.0, in_stock=False)])
    assert both_out[0].price == 40.0                                  # nothing in stock: cheapest
