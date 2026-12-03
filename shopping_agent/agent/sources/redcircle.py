"""Target (and other retailers) through the licensed RedCircle API: https://docs.trajectdata.com/redcircleapi
Field names are parsed defensively; compare with a sample response from your plan if prices look empty."""
from __future__ import annotations

from ..http import get_json
from ..models import Deal
from .base import Source, to_float


class RedCircleSource(Source):
    name = "redcircle"
    required_env = ("REDCIRCLE_API_KEY",)

    def search(self, query, category, limit):
        params = {"api_key": self.cfg.env("REDCIRCLE_API_KEY"), "type": "search", "search_term": query}
        zip_code = self.cfg.get("store", "location", "zip", default="")
        if zip_code:
            params["customer_zipcode"] = zip_code
        data = get_json("https://api.redcircleapi.com/request", params=params, min_interval=0.5)
        results = data.get("search_results", [])[:limit]
        return [d for d in (self._parse(r, category) for r in results) if d]

    @staticmethod
    def _parse(r: dict, category: str) -> Deal | None:
        product, offer = r.get("product") or {}, (r.get("offers") or {}).get("primary") or {}
        price = to_float(offer.get("price"))
        listed = to_float(offer.get("regular_price") or offer.get("list_price") or offer.get("was_price"))
        if not price or not product.get("title") or (listed and listed <= price):
            return None
        return Deal(source="redcircle", retailer="Target", title=product["title"], price=price, list_price=listed,
                    brand=product.get("brand") or "", category=category,
                    upc=str(product.get("upc") or product.get("gtin") or ""),
                    image_url=product.get("main_image") or "", url=product.get("link") or "")
