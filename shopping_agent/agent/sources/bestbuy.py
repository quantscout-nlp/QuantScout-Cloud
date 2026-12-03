"""Best Buy Products API (free key): https://bestbuyapis.github.io/api-documentation/"""
from __future__ import annotations

from urllib.parse import quote

from ..http import get_json
from ..models import Deal
from .base import Source, to_float

SHOW = "sku,name,salePrice,regularPrice,upc,image,url,onlineAvailability,manufacturer,onSale"


class BestBuySource(Source):
    name = "bestbuy"
    required_env = ("BESTBUY_API_KEY",)

    def search(self, query, category, limit):
        terms = "&".join(f"search={quote(w)}" for w in query.split())
        url = (f"https://api.bestbuy.com/v1/products(({terms})&onSale=true)"
               f"?apiKey={self.cfg.env('BESTBUY_API_KEY')}&format=json&pageSize={min(limit, 100)}"
               f"&sort=percentSavings.dsc&show={SHOW}")
        data = get_json(url, min_interval=0.3)
        return [d for d in (self._parse(p, category) for p in data.get("products", [])) if d]

    @staticmethod
    def _parse(p: dict, category: str) -> Deal | None:
        price = to_float(p.get("salePrice"))
        if not price or not p.get("name"):
            return None
        return Deal(source="bestbuy", retailer="Best Buy", title=p["name"], price=price,
                    list_price=to_float(p.get("regularPrice")), brand=p.get("manufacturer") or "",
                    category=category, upc=str(p.get("upc") or ""), image_url=p.get("image") or "",
                    url=p.get("url") or "", in_stock=bool(p.get("onlineAvailability", True)))
