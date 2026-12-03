"""CPSC recall screening (https://www.saferproducts.gov/RestWebServices/Recall).
ADVISORY: a clean result is not a guarantee. Check cpsc.gov before you buy toys and baby products."""
from __future__ import annotations

import logging
import re
from datetime import date, timedelta

from .http import get_json
from .models import Deal, normalize_upc

log = logging.getLogger("agent.safety")
STOP = {"the", "and", "for", "with", "set", "pack", "kids", "toy", "toys", "new", "girls", "boys", "inch"}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 and w not in STOP}


def recall_matches(deal: Deal, recalls: list[dict]) -> str | None:
    deal_upc, deal_tokens = normalize_upc(deal.upc), _tokens(deal.title)
    brand = deal.brand.lower().strip()
    for rc in recalls:
        names = " ".join((p.get("Name") or "") for p in rc.get("Products") or [])
        mfrs = " ".join((m.get("Name") or "") for m in rc.get("Manufacturers") or [])
        text = f"{rc.get('Title', '')} {rc.get('Description', '')} {names} {mfrs}".lower()
        upcs = {normalize_upc(u.get("UPC")) for u in rc.get("UPCs") or []}
        strong = bool(deal_upc and deal_upc in upcs)
        weak = bool(brand and brand in text and len(deal_tokens & _tokens(text)) >= 2)
        if strong or weak:
            return f"{rc.get('Title', 'recall')} {rc.get('URL', '')}".strip()
    return None


class RecallChecker:
    def __init__(self, cfg, offline: bool = False):
        self.enabled = bool(cfg.get("safety", "cpsc_recall_check", default=True)) and not offline
        self._cache: dict[str, list[dict]] = {}
        self.failures = 0

    def _fetch(self, term: str) -> list[dict]:
        if term not in self._cache:
            start = (date.today() - timedelta(days=365 * 4)).isoformat()
            self._cache[term] = get_json("https://www.saferproducts.gov/RestWebServices/Recall",
                                         params={"format": "json", "ProductName": term, "RecallDateStart": start},
                                         min_interval=0.5, retries=2)
        return self._cache[term]

    def check(self, deal: Deal) -> str | None:
        if not self.enabled or self.failures >= 3:
            return None
        words = sorted(_tokens(deal.title), key=len, reverse=True)[:2]
        if not words:
            return None
        try:
            return recall_matches(deal, self._fetch(" ".join(words)))
        except Exception as exc:
            self.failures += 1
            log.warning("recall check failed for %r: %s", deal.title[:40], exc)
            if self.failures >= 3:
                log.error("recall checks failing; skipping them for the rest of this run")
            return None
