"""Profit maths, rejection rules and de-duplication. Pure functions: easy to test."""
from __future__ import annotations

import math

from .config import Config
from .models import Deal


def dedupe(deals: list[Deal]) -> list[Deal]:
    """One row per product (UPC, else normalized title); keep the lowest buy price."""
    best: dict[str, Deal] = {}
    for d in deals:
        cur = best.get(d.product_key)
        if cur is None or d.price < cur.price:
            best[d.product_key] = d
    return list(best.values())


def estimate_resale(deal: Deal, cfg: Config) -> float | None:
    basis = cfg.get("scoring", "resale_basis", default="min")
    candidates = {"ebay": deal.ebay_price, "amazon": deal.amazon_price}
    avail = [p for p in candidates.values() if p]
    if not avail:
        return None
    if basis in candidates and candidates[basis]:
        price = candidates[basis]
    elif basis == "average":
        price = sum(avail) / len(avail)
    else:  # "min" or a basis with no data
        price = min(avail)
    return round(price * (1 - cfg.get("scoring", "resale_haircut", default=0.0)), 2)


def round_price(value: float, to_99: bool) -> float:
    if not to_99 or value < 2:
        return round(value, 2)
    return round(round(value) - 0.01, 2)


def shipping_estimate(deal: Deal, cfg: Config) -> float:
    table = cfg.get("scoring", "shipping_estimates", default={}) or {}
    for key in (deal.category, cfg.kind_of(deal.category), "default"):
        if key in table:
            return float(table[key])
    return 6.5


def demand_score(deal: Deal) -> float | None:
    parts = []
    if deal.sales_rank:
        parts.append(100 * max(0.0, 1 - math.log10(max(deal.sales_rank, 1)) / 6))
    if deal.ebay_count is not None:
        if deal.ebay_kind == "sold":
            parts.append(min(deal.ebay_count / 30, 1) * 100)
        else:  # active listings prove a market exists, not that it sells
            parts.append(min(deal.ebay_count / 200, 1) * 60)
    return round(sum(parts) / len(parts), 1) if parts else None


def _brand_in(brand_list: list[str], deal: Deal) -> bool:
    text = f"{deal.brand} {deal.title}".lower()
    return any(b.lower() in text for b in brand_list)


def evaluate(deal: Deal, cfg: Config) -> Deal:
    """Fill in profit/ROI/demand and decide APPROVABLE / REVIEW / REJECTED."""
    s = cfg.get
    deal.reasons, deal.flags = [], []

    if not deal.in_stock:
        deal.reasons.append("OUT_OF_STOCK")
    min_off = s("scoring", "min_percent_off", default=0)
    if min_off and deal.percent_off is not None and deal.percent_off < min_off:
        deal.reasons.append(f"DISCOUNT_UNDER_{min_off}%")
    if _brand_in(s("safety", "restricted_brands", default=[]), deal):
        deal.reasons.append("RESTRICTED_BRAND")
    if _brand_in(s("safety", "caution_brands", default=[]), deal):
        deal.flags.append("BRAND_CAUTION")
    if cfg.kind_of(deal.category) in ("footwear", "apparel") and _brand_in(
            s("safety", "authenticity_brands", default=[]), deal):
        deal.flags.append("VERIFY_SOURCING")
    if not deal.upc:
        deal.flags.append("NO_UPC")
    if deal.source == "slickdeals":
        deal.flags.append("LEAD_ONLY")

    deal.resale_price = estimate_resale(deal, cfg)
    deal.demand = demand_score(deal)
    deal.shipping = shipping_estimate(deal, cfg)
    deal.tax = round(deal.price * s("scoring", "buy_tax_rate", default=0.0), 2)
    to_99 = s("pricing", "round_to_99", default=True)

    if deal.resale_price:
        deal.sell_price = round_price(deal.resale_price * (1 - s("pricing", "undercut_pct", default=0.0)), to_99)
        deal.fees = round(deal.sell_price * s("scoring", "shopify_fee_pct", default=0.029)
                          + s("scoring", "shopify_fee_fixed", default=0.30), 2)
        deal.profit = round(deal.sell_price - deal.price - deal.tax - deal.fees - deal.shipping, 2)
        cost = deal.price + deal.tax
        deal.roi = round(deal.profit / cost, 4) if cost > 0 else None
        if deal.ebay_price and not deal.upc:
            deal.flags.append("MARKET_APPROX")  # matched by title, not barcode
        min_roi, min_profit = s("scoring", "min_roi", default=0.3), s("scoring", "min_profit", default=5.0)
        if deal.roi is not None and deal.roi < min_roi:
            deal.reasons.append(f"ROI_UNDER_{round(min_roi * 100)}%")
        if deal.profit < min_profit:
            deal.reasons.append(f"PROFIT_UNDER_${min_profit:g}")
        min_demand = s("scoring", "min_demand", default=0)
        if min_demand and deal.demand is not None and deal.demand < min_demand:
            deal.reasons.append("LOW_DEMAND")
    else:
        deal.sell_price = round_price(deal.price * s("pricing", "fallback_markup", default=1.6), to_99)
        deal.fees = deal.profit = deal.roi = None
        deal.flags.append("NO_MARKET_DATA")

    if deal.reasons:
        deal.status = "REJECTED"
    elif deal.resale_price is None:
        deal.status = "REVIEW"
    else:
        deal.status = "APPROVABLE"
    return deal


def compare_at_price(deal: Deal, cfg: Config) -> float | None:
    mode = cfg.get("pricing", "compare_at_mode", default="none")
    candidate = {"retail_list": deal.list_price, "market": deal.resale_price}.get(mode)
    if candidate and deal.sell_price and candidate > deal.sell_price:
        return round(candidate, 2)
    return None
