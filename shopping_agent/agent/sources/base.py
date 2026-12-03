"""Common interface for deal sources. Add a source = subclass Source and register it."""
from __future__ import annotations

import logging
from itertools import zip_longest

from ..config import Config
from ..models import Deal

log = logging.getLogger("agent.sources")


def to_float(value) -> float | None:
    try:
        if value in (None, "", "N/A"):
            return None
        return float(str(value).replace("$", "").replace(",", ""))
    except (TypeError, ValueError):
        return None


class Source:
    name = "base"
    required_env: tuple[str, ...] = ()

    def __init__(self, cfg: Config):
        self.cfg = cfg

    def missing_env(self) -> list[str]:
        return [e for e in self.required_env if not self.cfg.env(e)]

    def available(self) -> bool:
        return not self.missing_env()

    def search(self, query: str, category: str, limit: int) -> list[Deal]:
        raise NotImplementedError

    def queries(self) -> list[tuple[str, str]]:
        """(category, keyword) pairs, interleaved so a small budget still covers every category."""
        per_cat = [[(key, kw) for kw in cat.get("keywords", [])] for key, cat in self.cfg.categories.items()]
        return [q for group in zip_longest(*per_cat) for q in group if q]

    def collect(self) -> list[Deal]:
        budget = self.cfg.get("sources", "max_queries_per_source", default=12)
        limit = self.cfg.get("sources", "results_per_query", default=20)
        deals: list[Deal] = []
        failures = 0
        for category, keyword in self.queries()[:budget]:
            try:
                found = self.search(keyword, category, limit)
                log.info("%s: %r -> %d deals", self.name, keyword, len(found))
                deals += found
            except Exception as exc:  # one bad query must not stop the run
                failures += 1
                log.warning("%s: query %r failed: %s", self.name, keyword, exc)
                if failures >= 3:
                    log.error("%s: 3 failures, giving up on this source for this run", self.name)
                    break
        return deals
