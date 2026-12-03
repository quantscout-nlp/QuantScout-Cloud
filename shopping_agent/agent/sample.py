"""Built-in fake data so you can try the whole pipeline with no API keys:  python main.py scan --sample"""
from __future__ import annotations

from .models import Deal

# title, retailer, brand, category, price, list, upc, ebay_price, amazon_price, rank, in_stock, channel
_ROWS = [
    ("Barbie Dreamhouse Playset with Pool", "Walmart", "Barbie", "dolls", 49.00, 99.00, "887961000012", 109.0, 119.0, 2400, True, "online"),
    ("Barbie Dreamhouse Playset with Pool", "Target", "Barbie", "dolls", 62.00, 99.00, "887961000012", 109.0, 119.0, 2400, True, "online"),
    ("Baby Alive Doll Bottle Set", "Best Buy", "Baby Alive", "dolls", 19.00, 24.00, "630509000021", 22.0, 24.0, 15000, True, "online"),
    ("Giant Teddy Bear Plush 24 inch", "Walmart", "Vermont", "plush", 12.00, 25.00, "811111000033", 31.0, 29.0, 30000, True, "online"),
    ("Remote Control Monster Truck 1:16", "Best Buy", "Maisto", "toy_cars", 35.00, 70.00, "090159000044", 62.0, 68.0, 9000, True, "online"),
    ("Christmas LED Star Projector Light", "Target", "Brightown", "christmas", 14.00, 30.00, "850001000055", 28.0, 26.0, 7000, True, "online"),
    ("Christmas Glass Ornament Set 24 pc", "Walmart", "Sterling", "christmas", 9.00, 20.00, "850001000066", 19.0, 18.0, 40000, False, "online"),
    ("Mens Air Max Running Sneakers", "Walmart", "Nike", "sneakers", 55.00, 110.00, "195000000077", 95.0, 99.0, 5000, True, "online"),
    ("Womens Hooded Puffer Winter Coat", "Target", "Wild Fable", "outerwear", 39.00, 120.00, "", 80.0, None, None, True, "online"),
    ("Mens Fleece Pullover Hoodie", "Walmart", "George", "apparel", 9.00, 25.00, "", 24.0, None, None, True, "in-store"),
    ("Recalled Baby Rocker Seat", "Walmart", "SafeNest", "toys", 20.00, 60.00, "850001000088", 70.0, 72.0, 6000, True, "online"),
    ("Kids Building Blocks 500 pc at Walmart", "Slickdeals", "", "toys", 11.00, None, "", None, None, None, True, "online"),
    ("Winter Knit Beanie Hat", "Target", "Goodfellow", "apparel", 5.00, 12.00, "", None, None, None, True, "online"),
]


class SampleSource:
    name = "sample"

    def __init__(self, cfg):
        self.cfg = cfg

    def available(self) -> bool:
        return True

    def missing_env(self) -> list[str]:
        return []

    def collect(self) -> list[Deal]:
        out = []
        for title, retailer, brand, cat, price, lst, upc, *_rest, stock, channel in _ROWS:
            src = "slickdeals" if retailer == "Slickdeals" else "sample"
            out.append(Deal(source=src, retailer="Walmart" if src == "slickdeals" else retailer, title=title, price=price,
                            list_price=lst, brand=brand, category=cat, upc=upc, in_stock=stock, channel=channel,
                            location="Sample Store #1" if channel == "in-store" else "",
                            url=f"https://example.com/{upc or 'item'}", size="S, M, L" if cat in ("apparel", "outerwear") else ""))
        return out


class SampleMarket:
    name = "sample-market"

    def __init__(self, cfg):
        self.lookup_table = {r[0]: r for r in _ROWS}

    def available(self) -> bool:
        return True

    def lookup(self, deal: Deal) -> dict:
        row = self.lookup_table.get(deal.title)
        if not row or row[7] is None:
            return {}
        out = {"ebay_price": row[7], "ebay_count": 45, "ebay_kind": "sold"}
        if row[8]:
            out["amazon_price"] = row[8]
        if row[9]:
            out["sales_rank"] = row[9]
        return out


class SampleRecalls:
    enabled = True

    def check(self, deal: Deal):
        return "Sample recall notice (demo only)" if "Recalled" in deal.title else None
