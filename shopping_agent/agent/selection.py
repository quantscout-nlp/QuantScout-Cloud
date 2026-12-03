"""Which deals to promote: the ones you approved, else the best approvable ones."""
from __future__ import annotations

import csv
from pathlib import Path

from .models import Deal, load_deals
from .reports.excel import read_approvals


def select_deals(cfg, run_dir: Path, top_n: int | None = None, default_top: int = 10) -> list[Deal]:
    deals = load_deals(run_dir / "deals.json")
    if top_n:
        return [d for d in deals if d.status == "APPROVABLE"][:top_n]
    xlsx = sorted(run_dir.glob("deals_*.xlsx"))
    approved = read_approvals(xlsx[-1]) if xlsx else {}
    picks = [d for d in deals if d.deal_id in approved and d.status != "REJECTED"]
    return picks or [d for d in deals if d.status == "APPROVABLE"][:default_top]


def product_links(cfg) -> dict[str, dict]:
    """deal_id -> {url, handle} for products already created in Shopify."""
    path = cfg.path("output", "uploaded_log.csv")
    site = cfg.get("store", "website", default="").rstrip("/")
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as f:
        return {r["deal_id"]: {"url": f"{site}/products/{r['handle']}", "handle": r["handle"]} for r in csv.DictReader(f)}
