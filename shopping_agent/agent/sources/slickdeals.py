"""Slickdeals RSS search feed. Headline-only LEADS: no UPC, price read from the title.
Every lead is flagged LEAD_ONLY and must be verified by hand before buying."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus

from ..http import request
from ..models import Deal
from .base import Source, to_float

FEED = "https://slickdeals.net/newsearch.php?searcharea=deals&searchin=first&rss=1&hideexpired=1&q={q}"
PRICE = re.compile(r"\$\s?([\d,]+(?:\.\d{2})?)")
RETAILER = re.compile(r"\bat\s+([A-Z][\w&'.\- ]{1,30}?)(?:\s+(?:w/|with|via|\+)|\s*$)")


class SlickdealsSource(Source):
    name = "slickdeals"

    def available(self):
        return bool(self.cfg.get("sources", "slickdeals", "enabled", default=True))

    def search(self, query, category, limit):
        resp = request("GET", FEED.format(q=quote_plus(query)), min_interval=1.0,
                       headers={"User-Agent": "Mozilla/5.0 (deal research agent)"})
        return self.parse_feed(resp.text, category)[:limit]

    @staticmethod
    def parse_feed(xml_text: str, category: str) -> list[Deal]:
        deals = []
        for item in ET.fromstring(xml_text).iter("item"):
            title = (item.findtext("title") or "").strip()
            prices = [to_float(p) for p in PRICE.findall(title)]
            if not title or not prices or not prices[0]:
                continue
            m = RETAILER.search(title)
            deals.append(Deal(
                source="slickdeals", retailer=m.group(1).strip() if m else "See link", title=title,
                price=prices[0], list_price=prices[1] if len(prices) > 1 and prices[1] > prices[0] else None,
                category=category, url=(item.findtext("link") or "").strip(),
                notes="Headline lead from Slickdeals; verify price and stock at the retailer."))
        return deals
