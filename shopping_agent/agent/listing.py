"""Original product copy and listing fields built from facts (brand, category, size), not retailer text."""
from __future__ import annotations

import html
import re
from datetime import date

from .config import Config
from .models import Deal

_RETAILER_TAIL = re.compile(r"\s+(?:at|@|from)\s+[A-Z][\w&'. -]{1,25}$")
_JUNK = re.compile(r"\b(?:free shipping|w/ ?prime|clearance|save \d+%|deal|today only)\b", re.I)


def clean_title(deal: Deal, limit: int = 80) -> str:
    t = _RETAILER_TAIL.sub("", deal.title.strip())
    t = re.sub(r"\s+", " ", _JUNK.sub("", t)).strip(" -|,")
    if deal.brand and deal.brand.lower() not in t.lower():
        t = f"{deal.brand} {t}"
    return t[:limit].rstrip()


def size_list(deal: Deal) -> list[str]:
    return [s.strip() for s in re.split(r"[;,/|]", deal.size) if s.strip()][:30]


def sku(deal: Deal) -> str:
    return re.sub(r"\D", "", deal.upc) or f"SA-{deal.deal_id.upper()}"


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").upper()


_INTRO = {
    "toy": "A fun gift idea for kids: {t}. A great pick for birthdays, holidays and everyday play.",
    "seasonal": "Add some holiday cheer with {t}. Easy to gift, easy to enjoy all season.",
    "footwear": "Comfortable everyday style: {t}. Pick your size from the options on this page.",
    "apparel": "Easy, comfortable layers for the season: {t}. Choose your size from the options on this page.",
}
_NOTE = {"toy": "Please check the manufacturer's age recommendation on the package before gifting.",
         "footwear": "Sizing can vary by brand. Check the size chart if you are between sizes."}


def description_html(deal: Deal, cfg: Config) -> str:
    kind = cfg.kind_of(deal.category)
    title = clean_title(deal)
    facts = [("Brand", deal.brand), ("Category", cfg.label_of(deal.category)), ("Color", deal.color),
             ("Sizes", ", ".join(size_list(deal))), ("Condition", "New")]
    items = "".join(f"<li><strong>{k}:</strong> {html.escape(v)}</li>" for k, v in facts if v)
    parts = [f"<p>{html.escape(_INTRO.get(kind, _INTRO['seasonal']).format(t=title))}</p>", f"<ul>{items}</ul>"]
    if kind in _NOTE:
        parts.append(f"<p>{html.escape(_NOTE[kind])}</p>")
    return "".join(parts)


def seo(deal: Deal, cfg: Config) -> dict:
    store = cfg.get("store", "name", default="")
    title = clean_title(deal, 60)
    text = re.sub(r"<[^>]+>", " ", description_html(deal, cfg))
    return {"title": f"{title} | {store}"[:70] if store else title[:70],
            "description": re.sub(r"\s+", " ", text).strip()[:155]}


def tags(deal: Deal, cfg: Config) -> list[str]:
    out = [f"christmas-{date.today().year}", deal.category, cfg.label_of(deal.category), f"deal-{date.today().isoformat()}"]
    if cfg.kind_of(deal.category) in ("toy", "seasonal"):
        out.append("gift")
    if deal.brand:
        out.append(deal.brand)
    out += cfg.get("shopify", "extra_tags", default=[]) or []
    seen, result = set(), []
    for t in out:
        if t and t.lower() not in seen:
            seen.add(t.lower())
            result.append(t)
    return result
