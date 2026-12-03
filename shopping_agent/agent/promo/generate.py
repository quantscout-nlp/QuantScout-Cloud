"""`python main.py promo`: website copy, social captions, ad copy, Google Shopping feed, 30-day calendar."""
from __future__ import annotations

import csv
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import listing
from ..models import Deal
from ..selection import product_links, select_deals
from .content import DISPLAY, PLATFORMS, ad_variants, captions

GOOGLE_CATEGORY = {"toy": "Toys & Games > Toys", "seasonal": "Home & Garden > Decor > Seasonal & Holiday Decorations",
                   "footwear": "Apparel & Accessories > Shoes", "apparel": "Apparel & Accessories > Clothing"}
CHECKLIST = """# Google Shopping setup checklist

Easiest route: install the **Google & YouTube** app in Shopify, connect Google Merchant Center, and let it sync products.
The TSV feed in this folder is a backup / for checking field values.

1. Publish your products (drafts are not synced) and add YOUR OWN photos: clear, white or neutral background, no
   watermarks, no promotional text overlays. Do not use retailer photos unless you have the right to.
2. Merchant Center needs: a working website, shipping settings, a return policy page, contact information, and
   privacy/terms pages.
3. Each product needs price, availability, condition (new), brand and a GTIN (the UPC) where one exists.
   Apparel and shoes also need gender, age group, size and color.
4. Prices on the site must match the feed. Do not show a 'was' price that you never actually charged.
5. After approval, turn on free listings first; add Shopping ads only after a few sales.
6. Check Merchant Center > Diagnostics weekly for disapproved items.
"""


def _gender(title: str) -> tuple[str, str]:
    t = title.lower()
    age = "kids" if re.search(r"\b(kid|kids|boys?|girls?|toddler|baby)\b", t) else "adult"
    if re.search(r"\b(women|womens|women's|ladies|girls?)\b", t):
        return "female", age
    if re.search(r"\b(men|mens|men's|boys?)\b", t):
        return "male", age
    return "unisex", age


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([header, *rows])


def generate_promo(cfg, run_dir: Path, top_n: int | None = None) -> Path:
    out = run_dir / "promo"
    out.mkdir(exist_ok=True)
    deals = select_deals(cfg, run_dir, top_n)
    links = product_links(cfg)
    site = cfg.get("store", "website", default="")
    link_of = lambda d: links.get(d.deal_id, {}).get("url", site)
    caps = {d.deal_id: captions(d, cfg, link_of(d)) for d in deals}

    # --- social captions
    rows = [[d.deal_id, listing.clean_title(d), p, caps[d.deal_id][p]["text"], caps[d.deal_id][p]["note"]]
            for d in deals for p in PLATFORMS]
    _write_csv(out / "social_captions.csv", ["deal_id", "product", "platform", "caption", "format_note"], rows)
    md = ["# Social captions (copy, paste, post)\n"]
    for d in deals:
        md.append(f"## {listing.clean_title(d)}  ({d.deal_id})\n")
        for p in PLATFORMS:
            md.append(f"**{DISPLAY[p]}**  _{caps[d.deal_id][p]['note']}_\n\n```\n{caps[d.deal_id][p]['text']}\n```\n")
    (out / "social_captions.md").write_text("\n".join(md), encoding="utf-8")

    # --- ad copy
    _write_csv(out / "ad_copy.csv", ["deal_id", "product", "angle", "headline (30)", "description (90)"],
               [[d.deal_id, listing.clean_title(d), a["angle"], a["headline"], a["description"]] for d in deals for a in ad_variants(d, cfg)])

    # --- website copy
    cats = {d.category for d in deals}
    w = [f"# Website copy ({date.today()})\n", "## Homepage banner ideas\n",
         f"- Headline: Gifts for everyone on your list\n- Sub: New {', '.join(cfg.label_of(c) for c in sorted(cats))[:90]} added this week\n- Button: Shop gifts\n",
         "## Collection descriptions\n"]
    for c in sorted(cats):
        w.append(f"**{cfg.label_of(c)}**\n\nShop {cfg.label_of(c).lower()} picked for gifting and everyday use. "
                 f"New items are added often, so check back.\n")
    w.append("## Product SEO\n")
    for d in deals:
        s = listing.seo(d, cfg)
        w.append(f"- **{listing.clean_title(d)}**\n  - SEO title: {s['title']}\n  - Meta description: {s['description']}")
    (out / "website_copy.md").write_text("\n".join(w), encoding="utf-8")

    # --- Google Shopping feed (uploaded products only: it needs their real URLs)
    feed_cols = ["id", "title", "description", "link", "image_link", "price", "availability", "condition", "brand", "gtin",
                 "identifier_exists", "google_product_category", "product_type", "gender", "age_group", "size", "color"]
    feed = []
    for d in deals:
        if d.deal_id not in links:
            continue
        kind, (gender, age) = cfg.kind_of(d.category), _gender(d.title)
        digits = "".join(c for c in d.upc if c.isdigit())
        feed.append([listing.sku(d), listing.clean_title(d, 150), re.sub(r"<[^>]+>", " ", listing.description_html(d, cfg)).strip()[:4900],
                     links[d.deal_id]["url"], d.image_url if cfg.get("shopify", "upload_retailer_images", default=False) else "",
                     f"{d.sell_price:.2f} USD", "in_stock", "new", d.brand, digits if len(digits) >= 8 else "",
                     "yes" if digits and d.brand else "no", GOOGLE_CATEGORY.get(kind, ""), cfg.label_of(d.category),
                     gender if kind in ("apparel", "footwear") else "", age if kind in ("apparel", "footwear") else "",
                     d.size.replace(";", ",") if kind in ("apparel", "footwear") else "", d.color])
    with (out / "google_shopping_feed.tsv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f, delimiter="\t").writerows([feed_cols, *feed])
    (out / "google_shopping_checklist.md").write_text(CHECKLIST, encoding="utf-8")

    # --- 30-day calendar: platforms and deals rotate so nothing repeats on the same platform back to back
    days, per_day = cfg.get("promo", "calendar_days", default=30), cfg.get("promo", "posts_per_day", default=3)
    times = cfg.get("promo", "best_times", default={}) or {}
    plats = [p for p in cfg.get("promo", "platforms", default=PLATFORMS) if p in PLATFORMS]
    cal, n = [], 0
    for day in range(days):
        when = date.today() + timedelta(days=day + 1)
        for _ in range(per_day if deals else 0):
            p, d = plats[n % len(plats)], deals[(n * 3 + n // len(plats)) % len(deals)] if deals else None
            n += 1
            vertical = p in ("instagram", "tiktok", "snapchat", "youtube")
            cal.append([when.isoformat(), times.get(p, "12:00"), p, d.deal_id, listing.clean_title(d),
                        caps[d.deal_id][p]["text"], "vertical video 9:16 (see video plans)" if vertical else "photo or short video", "TO POST"])
    _write_csv(out / "content_calendar.csv", ["date", "time", "platform", "deal_id", "product", "caption", "asset_needed", "status"], cal)
    return out
