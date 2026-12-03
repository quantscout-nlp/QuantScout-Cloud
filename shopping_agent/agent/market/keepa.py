"""Keepa: Amazon price and sales rank by UPC/EAN. https://keepa.com/#!discuss/t/product-object/116
Keepa prices are integer cents; -1 means "no data". Needs a UPC, so title-only deals are skipped."""
from __future__ import annotations

from ..http import get_json
from ..models import Deal

AMAZON, NEW, SALES_RANK = 0, 1, 3  # indexes into stats.current / stats.avg90


def _cents(arr, idx) -> float | None:
    try:
        v = arr[idx]
    except (TypeError, IndexError):
        return None
    return round(v / 100, 2) if isinstance(v, (int, float)) and v > 0 else None


def parse_product(product: dict) -> dict:
    stats = product.get("stats") or {}
    cur, avg = stats.get("current") or [], stats.get("avg90") or []
    price = _cents(avg, AMAZON) or _cents(avg, NEW) or _cents(cur, AMAZON) or _cents(cur, NEW)  # 90-day average resists spikes
    rank = cur[SALES_RANK] if len(cur) > SALES_RANK and isinstance(cur[SALES_RANK], int) and cur[SALES_RANK] > 0 else None
    out = {}
    if price:
        out["amazon_price"] = price
    if rank:
        out["sales_rank"] = rank
    return out


class KeepaMarket:
    name = "keepa"
    required_env = ("KEEPA_API_KEY",)

    def __init__(self, cfg):
        self.cfg = cfg

    def available(self) -> bool:
        return bool(self.cfg.env("KEEPA_API_KEY"))

    def lookup(self, deal: Deal) -> dict:
        if not deal.upc:
            return {}
        data = get_json("https://api.keepa.com/product", min_interval=1.0,
                        params={"key": self.cfg.env("KEEPA_API_KEY"), "domain": 1, "code": deal.upc, "stats": 90})
        products = data.get("products") or []
        return parse_product(products[0]) if products else {}
