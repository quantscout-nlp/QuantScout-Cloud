import base64

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import agent.http as http
from agent.categories import classify
from agent.market.ebay import clean_query, median_price
from agent.market.keepa import parse_product
from agent.models import Deal
from agent.safety import recall_matches
from agent.sources.bestbuy import BestBuySource
from agent.sources.instore import COLUMNS, InStoreSource, write_template
from agent.sources.redcircle import RedCircleSource
from agent.sources.slickdeals import SlickdealsSource
from agent.sources.walmart import WalmartSource, sign_headers


def test_bestbuy_parse():
    d = BestBuySource._parse({"name": "Doll", "salePrice": 10, "regularPrice": 20, "upc": "123456789012",
                              "onlineAvailability": True, "manufacturer": "Mattel"}, "dolls")
    assert d.price == 10 and d.list_price == 20 and d.brand == "Mattel" and d.percent_off == 50.0
    assert BestBuySource._parse({"name": "x"}, "dolls") is None


def test_walmart_parse_skips_non_sale_and_signature_verifies():
    assert WalmartSource._parse({"name": "x", "salePrice": 10, "msrp": 10}, "toys") is None
    d = WalmartSource._parse({"name": "x", "salePrice": 8, "msrp": 10, "upc": "1", "stock": "Available"}, "toys")
    assert d.list_price == 10 and d.in_stock
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    h = sign_headers("consumer-1", "2", pem, timestamp_ms=1700000000000)
    canonical = "consumer-1\n1700000000000\n2\n"   # values ordered by header name, each followed by newline
    key.public_key().verify(base64.b64decode(h["WM_SEC.AUTH_SIGNATURE"]), canonical.encode(), padding.PKCS1v15(), hashes.SHA256())


def test_redcircle_parse():
    d = RedCircleSource._parse({"product": {"title": "Plush", "link": "u", "brand": "B"},
                                "offers": {"primary": {"price": 5, "regular_price": 9}}}, "plush")
    assert d.retailer == "Target" and d.percent_off == 44.4


def test_slickdeals_feed_parse():
    xml = """<rss><channel><item><title>Barbie Doll Set for $12.99 (was $25) at Walmart + Free Shipping</title>
    <link>http://x/1</link></item><item><title>No price here</title></item></channel></rss>"""
    deals = SlickdealsSource.parse_feed(xml, "dolls")
    assert len(deals) == 1 and deals[0].price == 12.99 and deals[0].list_price == 25.0 and deals[0].retailer == "Walmart"


def test_ebay_median_trims_outliers_and_query():
    assert median_price([20, 21, 22, 23, 24, 500, 1]) == 22
    assert median_price([]) is None
    assert clean_query(Deal(source="s", retailer="r", title="Big Teddy Bear 24 inch", price=1, brand="Vermont")).startswith("Vermont Big")


def test_keepa_parse_cents_and_missing():
    p = {"stats": {"current": [-1, 2499, -1, 5200], "avg90": [-1, 2599]}}
    assert parse_product(p) == {"amazon_price": 25.99, "sales_rank": 5200}
    assert parse_product({"stats": {"current": [-1, -1, -1, -1]}}) == {}


def test_recall_matching_upc_and_brand_tokens():
    deal = Deal(source="s", retailer="r", title="Acme Baby Rocker Seat", price=1, brand="Acme", upc="850001000088")
    by_upc = [{"Title": "Rocker recall", "UPCs": [{"UPC": "850001000088"}], "Products": []}]
    by_text = [{"Title": "Acme recalls baby rocker seats", "Products": [{"Name": "Acme Baby Rocker"}], "Manufacturers": []}]
    other = [{"Title": "Other brand crib recall", "Products": [{"Name": "Crib"}]}]
    assert recall_matches(deal, by_upc) and recall_matches(deal, by_text) and recall_matches(deal, other) is None


def test_instore_csv_roundtrip(cfg):
    src = InStoreSource(cfg)
    assert write_template(src.path) and not write_template(src.path)
    assert src.collect() == []  # the example row is ignored
    src.path.write_text(",".join(COLUMNS) + "\nTarget,Main St,Mens Puffer Coat,Nike,,,89.99,39.99,4,M;L,black,,\n", encoding="utf-8")
    d = src.collect()[0]
    assert (d.price, d.list_price, d.channel, d.quantity_seen, d.category) == (39.99, 89.99, "in-store", 4, "outerwear")


def test_classify(cfg):
    assert classify("Women's Winter Puffer Coat", cfg.categories) == "outerwear"
    assert classify("Barbie fashion doll", cfg.categories) == "dolls"


def test_http_retries_then_succeeds(monkeypatch):
    calls, naps = [], []

    class R:
        def __init__(self, code): self.status_code, self.headers, self.text = code, {"Retry-After": "2"}, "x"

    def fake(method, url, **kw):
        calls.append(1)
        return R(429 if len(calls) < 3 else 200)

    monkeypatch.setattr(http.requests, "request", fake)
    monkeypatch.setattr(http, "sleep", naps.append)
    assert http.request("GET", "https://example.com/a").status_code == 200
    assert len(calls) == 3 and naps == [2.0, 2.0]


def test_http_4xx_raises_without_retry(monkeypatch):
    class R:
        status_code, headers, text = 403, {}, "no"
    monkeypatch.setattr(http.requests, "request", lambda *a, **k: R())
    try:
        http.request("GET", "https://example.com/b")
        assert False
    except http.HTTPFailure as e:
        assert "403" in str(e)
