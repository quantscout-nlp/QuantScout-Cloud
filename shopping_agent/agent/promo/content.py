"""Truthful, ready-to-post copy for each platform. No fake urgency, no invented 'was' prices, no fake reviews."""
from __future__ import annotations

import re
import textwrap

from .. import listing
from ..models import Deal

KIND_TAGS = {"toy": ["toys", "giftsforkids", "kidsgifts"], "seasonal": ["christmas", "holidaygifts", "giftideas"],
             "footwear": ["sneakers", "sneakerhead", "shoeoftheday"], "apparel": ["winterfashion", "ootd", "cozyseason"]}
CATEGORY_TAGS = {"dolls": ["dolls", "barbie", "dollcollector"], "plush": ["plush", "stuffedanimals", "teddybear"],
                 "toy_cars": ["toycars", "rccars", "diecast"], "outerwear": ["wintercoat", "puffer", "winterstyle"],
                 "christmas": ["christmasdecor", "stockingstuffers"], "sneakers": ["kicks", "sneakerdeals"]}
HOOK = {"toy": "Gift idea", "seasonal": "Holiday find", "footwear": "Sneaker find", "apparel": "Cozy-season find"}
BENEFIT = {"toy": "A gift kids can actually play with.", "seasonal": "Easy to gift and fun to display.",
           "footwear": "Everyday comfort with a clean look.", "apparel": "Warm, easy layers for cold days."}
DISPLAY = {"facebook": "Facebook", "instagram": "Instagram", "tiktok": "TikTok", "snapchat": "Snapchat",
           "threads": "Threads", "whatsapp": "WhatsApp", "youtube": "YouTube"}
PLATFORMS = ["facebook", "instagram", "tiktok", "snapchat", "threads", "whatsapp", "youtube"]


def short(text: str, width: int) -> str:
    return textwrap.shorten(text, width=width, placeholder="") if len(text) > width else text


def hashtags(deal: Deal, cfg, n: int) -> list[str]:
    kind = cfg.kind_of(deal.category)
    raw = KIND_TAGS.get(kind, []) + CATEGORY_TAGS.get(deal.category, []) + list(cfg.get("promo", "extra_hashtags", default=[]) or [])
    if deal.brand:
        raw.append(re.sub(r"[^a-z0-9]", "", deal.brand.lower()))
    seen, out = set(), []
    for t in raw:
        t = t.lstrip("#").lower()
        if t and t not in seen:
            seen.add(t)
            out.append("#" + t)
    return out[:n]


def captions(deal: Deal, cfg, link: str = "") -> dict[str, dict]:
    """platform -> {'text': ..., 'note': ...}"""
    kind, title = cfg.kind_of(deal.category), listing.clean_title(deal, 70)
    price = f"${deal.sell_price:,.2f}" if deal.sell_price else ""
    hook, benefit = HOOK.get(kind, "New find"), BENEFIT.get(kind, "")
    link = link or cfg.get("store", "website", default="")
    store = cfg.get("store", "name", default="our store")
    tags = lambda n: " ".join(hashtags(deal, cfg, n))
    return {
        "facebook": {"text": f"{hook}: {title} - {price}\n{benefit}\nShop here: {link}\n{tags(3)}", "note": "photo or short video"},
        "instagram": {"text": f"{hook}: {title} - {price}\n{benefit}\nLink in bio to shop.\n\n{tags(10)}",
                      "note": "Reel or carousel; links are not clickable in captions"},
        "tiktok": {"text": short(f"{hook}! {title} {price}. Link in bio.", 120) + f" {tags(4)}", "note": "vertical video, hook in first 2 seconds"},
        "snapchat": {"text": short(f"{title} {price}", 80), "note": "on-screen text for Spotlight/Story; add link sticker"},
        "threads": {"text": short(f"{hook}: {title} for {price}. {benefit} {link}", 480) + f" {tags(1)}", "note": "one topic tag works best"},
        "whatsapp": {"text": f"Hi! {title} is now at {store} for {price}. Tap to see it: {link}\n(Send only to people who opted in to hear from you.)",
                     "note": "broadcast list or Status; share the product link from your WhatsApp Business catalog"},
        "youtube": {"text": f"{title} - {hook} | {store}"[:100] + f"\n\n{benefit} Available now for {price}.\nShop: {link}\n\n{tags(6)}",
                    "note": "first line is the video title (100 characters max); the rest is the description"},
    }


def ad_variants(deal: Deal, cfg) -> list[dict]:
    kind, title, store = cfg.kind_of(deal.category), listing.clean_title(deal, 60), cfg.get("store", "name", default="")
    label, price = cfg.label_of(deal.category), f"${deal.sell_price:,.2f}" if deal.sell_price else ""
    return [
        {"angle": "product", "headline": short(title, 30), "description": short(f"{BENEFIT.get(kind, '')} Shop {store} today.", 90)},
        {"angle": "price", "headline": short(f"{label} from {price}", 30), "description": short(f"{title}. Order online at {store}.", 90)},
        {"angle": "gift", "headline": short(f"Gift idea: {label}", 30), "description": short(f"Find a gift they will use. {title}.", 90)},
    ]
