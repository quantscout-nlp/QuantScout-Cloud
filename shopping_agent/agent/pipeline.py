"""The daily scan: collect -> dedupe -> remember -> enrich with resale data -> score -> reports."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .config import Config
from .history import History
from .market.ebay import EbayMarket
from .market.keepa import KeepaMarket
from .models import Deal, save_deals
from .safety import RecallChecker
from .scoring import dedupe, evaluate
from .sample import SampleMarket, SampleRecalls, SampleSource
from .sources.bestbuy import BestBuySource
from .sources.instore import InStoreSource
from .sources.redcircle import RedCircleSource
from .sources.slickdeals import SlickdealsSource
from .sources.walmart import WalmartSource

log = logging.getLogger("agent.pipeline")
ORDER = {"APPROVABLE": 0, "REVIEW": 1, "REJECTED": 2}


@dataclass
class ScanResult:
    deals: list[Deal]
    out_dir: Path | None = None
    xlsx: Path | None = None
    docx: Path | None = None
    hidden_seen: int = 0
    skipped_sources: list[str] = field(default_factory=list)
    counts: dict = field(default_factory=dict)


def build_sources(cfg: Config, sample: bool):
    if sample:
        return [SampleSource(cfg)], []
    active, skipped = [], []
    for cls in (WalmartSource, BestBuySource, RedCircleSource, SlickdealsSource, InStoreSource):
        src = cls(cfg)
        if src.available():
            active.append(src)
        else:
            why = ", ".join(src.missing_env()) or "not configured"
            skipped.append(f"{src.name} (missing {why})")
            log.warning("skipping source %s: missing %s", src.name, why)
    return active, skipped


def build_markets(cfg: Config, sample: bool):
    if sample:
        return [SampleMarket(cfg)]
    markets = []
    for m in (EbayMarket(cfg), KeepaMarket(cfg)):
        if m.available():
            markets.append(m)
        else:
            log.warning("no %s key: resale estimates will be weaker", m.name)
    return markets


def enrich(deals: list[Deal], markets, cfg: Config) -> set[str]:
    """Look up resale data for the best candidates. Returns the ids that were looked up."""
    limit = cfg.get("scoring", "enrich_limit", default=80)
    order = sorted(deals, key=lambda d: (0 if d.channel == "in-store" else 1, -(d.percent_off or 0)))[:limit]
    failures = {m.name: 0 for m in markets}
    for d in order:
        for m in markets:
            if failures[m.name] >= 3:
                continue
            try:
                for k, v in m.lookup(d).items():
                    setattr(d, k, v)
                failures[m.name] = 0
            except Exception as exc:
                failures[m.name] += 1
                log.warning("%s lookup failed for %r: %s", m.name, d.title[:40], exc)
                if failures[m.name] >= 3:
                    log.error("%s failed 3 times in a row; skipping it for the rest of this run", m.name)
    return {d.deal_id for d in order}


def run_scan(cfg: Config, *, sample: bool = False, dry_run: bool = False, only: list[str] | None = None,
             make_reports: bool = True) -> ScanResult:
    sources, skipped = build_sources(cfg, sample)
    if not sources:
        log.error("no sources available: add keys to .env or use --sample")
    raw: list[Deal] = []
    for src in sources:
        try:
            raw += src.collect()
        except Exception as exc:
            log.error("source %s crashed: %s", getattr(src, "name", src), exc)
    if only:
        raw = [d for d in raw if d.category in only]
    log.info("collected %d raw deals", len(raw))

    deals = dedupe(raw)
    history = None if (sample or dry_run) else History(cfg.path("data", "history.sqlite"))
    hidden = 0
    if history:
        history.annotate(deals)
        if cfg.get("scoring", "hide_seen_unchanged", default=True):
            keep = [d for d in deals if not (d.seen_before and d.prev_price == d.price)]
            hidden, deals = len(deals) - len(keep), keep

    looked_up = enrich(deals, build_markets(cfg, sample), cfg)
    recalls = SampleRecalls() if sample else RecallChecker(cfg)
    for d in deals:
        evaluate(d, cfg)
        if d.deal_id not in looked_up and d.resale_price is None:
            d.flags.append("NOT_ENRICHED")
        if d.status in ("APPROVABLE", "REVIEW"):
            hit = recalls.check(d)
            if hit:
                d.reasons.append(f"RECALL: {hit}"[:160])
                d.status = "REJECTED"
    deals.sort(key=lambda d: (ORDER[d.status], -(d.profit if d.profit is not None else -1e9)))

    result = ScanResult(deals=deals, hidden_seen=hidden, skipped_sources=skipped,
                        counts={s: sum(1 for d in deals if d.status == s) for s in ORDER})
    if history:
        history.record(deals)
        history.close()
    if dry_run or not make_reports:
        return result

    from .reports.excel import write_excel
    from .reports.word import write_word
    result.out_dir = cfg.path("output", date.today().isoformat())
    result.out_dir.mkdir(parents=True, exist_ok=True)
    save_deals(deals, result.out_dir / "deals.json")
    result.xlsx = write_excel(deals, cfg, result.out_dir / f"deals_{date.today().isoformat()}.xlsx", result)
    result.docx = write_word(deals, cfg, result.out_dir / f"top_deals_{date.today().isoformat()}.docx", result)
    return result
