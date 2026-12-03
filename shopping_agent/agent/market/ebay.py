"""eBay resale prices.
- Browse API (default): ACTIVE fixed-price listings. This is what a normal developer key can read.
- Marketplace Insights (SOLD prices) is restricted by eBay; if your keyset is approved it is used automatically.
"""
from __future__ import annotations

import base64
import logging
import re
import statistics
import time

from ..http import HTTPFailure, request
from ..models import Deal

log = logging.getLogger("agent.market")
SCOPE = "https://api.ebay.com/oauth/api_scope"


def clean_query(deal: Deal, max_words: int = 8) -> str:
    words = re.findall(r"[A-Za-z0-9']+", deal.title)
    brand = deal.brand.strip()
    if brand and brand.lower() not in deal.title.lower():
        words = brand.split() + words
    return " ".join(words[:max_words])


def median_price(prices: list[float]) -> float | None:
    prices = sorted(p for p in prices if p and p > 0)
    if not prices:
        return None
    if len(prices) >= 5:  # trim the outer fifth so one junk listing can't move the median
        cut = len(prices) // 5
        prices = prices[cut:-cut]
    return round(statistics.median(prices), 2)


class EbayMarket:
    name = "ebay"
    required_env = ("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET")

    def __init__(self, cfg):
        self.cfg, self._token, self._expires, self.insights_ok = cfg, "", 0.0, True

    def available(self) -> bool:
        return all(self.cfg.env(e) for e in self.required_env)

    def _auth(self) -> dict:
        if not self._token or time.time() > self._expires - 60:
            cred = base64.b64encode(f"{self.cfg.env('EBAY_CLIENT_ID')}:{self.cfg.env('EBAY_CLIENT_SECRET')}".encode()).decode()
            r = request("POST", "https://api.ebay.com/identity/v1/oauth2/token",
                        headers={"Authorization": f"Basic {cred}", "Content-Type": "application/x-www-form-urlencoded"},
                        data={"grant_type": "client_credentials", "scope": SCOPE})
            body = r.json()
            self._token, self._expires = body["access_token"], time.time() + int(body.get("expires_in", 7200))
        return {"Authorization": f"Bearer {self._token}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"}

    def lookup(self, deal: Deal) -> dict:
        query = {"gtin": deal.upc} if deal.upc else {"q": clean_query(deal)}
        if self.insights_ok:
            try:
                r = request("GET", "https://api.ebay.com/buy/marketplace_insights/v1_beta/item_sales/search",
                            headers=self._auth(), params={**query, "limit": 50}, min_interval=0.3, retries=1)
                sales = r.json().get("itemSales", [])
                prices = [float((s.get("lastSoldPrice") or {}).get("value", 0)) for s in sales]
                if prices:
                    return {"ebay_price": median_price(prices), "ebay_count": len(prices), "ebay_kind": "sold"}
            except HTTPFailure as exc:
                log.info("eBay sold-price API not available (%s); using active listings", str(exc)[:80])
                self.insights_ok = False
        r = request("GET", "https://api.ebay.com/buy/browse/v1/item_summary/search", headers=self._auth(),
                    params={**query, "limit": 50, "filter": "buyingOptions:{FIXED_PRICE},conditions:{NEW},priceCurrency:USD"},
                    min_interval=0.3)
        body = r.json()
        prices = [float((i.get("price") or {}).get("value", 0)) for i in body.get("itemSummaries", [])]
        if not prices:
            return {}
        return {"ebay_price": median_price(prices), "ebay_count": int(body.get("total", len(prices))), "ebay_kind": "active"}
