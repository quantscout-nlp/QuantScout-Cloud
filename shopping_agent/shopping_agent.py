#!/usr/bin/env python3
"""Shopping Agent: one script for daily retail-arbitrage deal hunting.

  python shopping_agent.py scan                 research deals, score them, write Excel + Word reports
  python shopping_agent.py scan --sample        same, with built-in fake data (no API keys needed)
  python shopping_agent.py scan --dry-run       print results only; write no files and no history
  python shopping_agent.py upload               push rows you marked approved = Y to Shopify as DRAFT products
  python shopping_agent.py promo                captions, ad copy, Google feed, 30-day calendar
  python shopping_agent.py video                shot lists and scripts (add --render for photo slideshows)
  python shopping_agent.py daily                scan + promo + video + email the reports
  python shopping_agent.py instore-template     create data/instore_finds.csv for typing in store finds
  python shopping_agent.py check                test your Best Buy and Shopify keys

Settings live in config.yaml, secrets in .env. See README.md.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from itertools import zip_longest
from pathlib import Path
from urllib.parse import quote, quote_plus, urlparse
import argparse
import base64
import csv
import hashlib
import html
import io
import json
import logging
import math
import os
import re
import smtplib
import sqlite3
import statistics
import sys
import textwrap
import time
import xml.etree.ElementTree as ET

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from docx import Document
    from docx.shared import Inches, Pt
    from dotenv import load_dotenv
    from openpyxl import Workbook, load_workbook
    from openpyxl.formatting.rule import CellIsRule, FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    import requests
    import yaml
except ImportError as _missing:  # friendlier than a traceback
    sys.exit(f"Missing package '{_missing.name}'. Run:  pip install -r requirements.txt")

log = logging.getLogger("shopping_agent")
sleep = time.sleep  # tests replace this


# ============================================================================
# agent.config: Configuration: config.yaml for settings, .env for secrets.
# ============================================================================

ROOT = Path(__file__).resolve().parent


class Config:
    def __init__(self, data: dict, root: Path = ROOT):
        self.data = data
        self.root = Path(root)

    def get(self, *path, default=None):
        cur = self.data
        for p in path:
            if not isinstance(cur, dict) or p not in cur:
                return default
            cur = cur[p]
        return cur if cur is not None else default

    def env(self, name: str, default: str = "") -> str:
        return os.environ.get(name, default).strip()

    def path(self, *parts) -> Path:
        return self.root.joinpath(*parts)

    @property
    def categories(self) -> dict:
        return self.get("categories", default={}) or {}

    def kind_of(self, category_key: str) -> str:
        return (self.categories.get(category_key) or {}).get("kind", "seasonal")

    def label_of(self, category_key: str) -> str:
        return (self.categories.get(category_key) or {}).get("label", category_key or "Other")


def load_config(path: str | Path | None = None) -> Config:
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    load_dotenv(cfg_path.parent / ".env")
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return Config(data, cfg_path.parent)


# ============================================================================
# agent.models: The Deal record that flows through scan -> report -> upload -> promo.
# ============================================================================

_STOP = {"the", "a", "an", "and", "of", "for", "with", "in", "by", "to", "new"}


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


def normalize_title(title: str) -> str:
    words = re.findall(r"[a-z0-9]+", (title or "").lower().replace("'", "").replace("’", ""))
    return " ".join(sorted({w for w in words if w not in _STOP}))


def normalize_upc(upc: str | None) -> str:
    digits = re.sub(r"\D", "", upc or "").lstrip("0")  # UPC-12 and EAN-13 compare equal
    return digits if len(digits) >= 8 else ""


@dataclass
class Deal:
    # --- from the source ---
    source: str
    retailer: str
    title: str
    price: float
    url: str = ""
    list_price: float | None = None
    brand: str = ""
    category: str = ""
    upc: str = ""
    image_url: str = ""
    in_stock: bool = True
    channel: str = "online"          # online | in-store
    location: str = ""
    quantity_seen: int | None = None
    size: str = ""                   # "S, M, L" or "8;9;10"
    color: str = ""
    notes: str = ""
    checked_at: str = field(default_factory=now_iso)
    # --- market data ---
    ebay_price: float | None = None
    ebay_count: int | None = None
    ebay_kind: str = ""              # sold | active
    amazon_price: float | None = None
    sales_rank: int | None = None
    # --- scoring ---
    resale_price: float | None = None
    sell_price: float | None = None
    fees: float | None = None
    shipping: float | None = None
    tax: float | None = None
    profit: float | None = None
    roi: float | None = None
    demand: float | None = None
    status: str = "NEW"              # APPROVABLE | REVIEW | REJECTED
    reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    # --- history ---
    seen_before: bool = False
    prev_price: float | None = None

    @property
    def product_key(self) -> str:
        upc = normalize_upc(self.upc)
        return f"u:{upc}" if upc else f"t:{normalize_title(self.title)}"

    @property
    def deal_id(self) -> str:
        raw = f"{self.product_key}|{self.retailer.lower()}|{self.channel}|{self.location.lower()}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

    @property
    def percent_off(self) -> float | None:
        if self.list_price and self.price and self.list_price > self.price > 0:
            return round((1 - self.price / self.list_price) * 100, 1)
        return None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["deal_id"] = self.deal_id
        d["percent_off"] = self.percent_off
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Deal":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


def save_deals(deals: list[Deal], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([d.to_dict() for d in deals], indent=2), encoding="utf-8")


def load_deals(path: Path) -> list[Deal]:
    return [Deal.from_dict(d) for d in json.loads(Path(path).read_text(encoding="utf-8"))]


# ============================================================================
# agent.http: HTTP with retries, exponential backoff, Retry-After support and per-host pacing.
# ============================================================================

_last_call: dict[str, float] = {}


class HTTPFailure(Exception):
    pass


def _retry_after(resp: requests.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    try:
        return float(value) if value else None
    except ValueError:
        return None


def request(method: str, url: str, *, retries: int = 4, backoff: float = 1.5,
            timeout: float = 30, min_interval: float = 0.0, **kwargs) -> requests.Response:
    host = urlparse(url).netloc
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        wait = _last_call.get(host, 0.0) + min_interval - time.monotonic()
        if min_interval and wait > 0:
            sleep(wait)
        try:
            _last_call[host] = time.monotonic()
            resp = requests.request(method, url, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < retries:
                sleep(backoff * (2 ** attempt))
                continue
            break
        if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            delay = _retry_after(resp) or backoff * (2 ** attempt)
            log.warning("%s returned %s; retrying in %.1fs", host, resp.status_code, delay)
            sleep(min(delay, 60))
            continue
        if resp.status_code >= 400:
            raise HTTPFailure(f"{resp.status_code} from {host}: {resp.text[:200]}")
        return resp
    raise HTTPFailure(f"network error talking to {host}: {last_exc}")


def get_json(url: str, **kwargs):
    return request("GET", url, **kwargs).json()


# ============================================================================
# agent.categories: Guess a category key from free text (used for in-store rows and headline leads).
# ============================================================================

_GENERIC = {"mens", "womens", "kids", "toys", "gifts", "pants", "set", "doll"}


def classify(text: str, categories: dict) -> str:
    haystack = set(re.findall(r"[a-z0-9]+", (text or "").lower().replace("'", "")))
    best, best_score = "", 0
    for key, cat in categories.items():
        score = 0
        for kw in cat.get("keywords", []):
            words = [w for w in re.findall(r"[a-z0-9]+", kw.lower()) if w not in _GENERIC]
            score += sum(1 for w in words if len(w) > 2 and w.rstrip("s") in {h.rstrip("s") for h in haystack})
        if score > best_score:
            best, best_score = key, score
    return best


# ============================================================================
# agent.scoring: Profit maths, rejection rules and de-duplication. Pure functions: easy to test.
# ============================================================================

def dedupe(deals: list[Deal]) -> list[Deal]:
    """One row per product (UPC, else normalized title). Keep an in-stock offer if there is one, then the lowest price."""
    best: dict[str, Deal] = {}
    for d in deals:
        cur = best.get(d.product_key)
        if cur is None or (not d.in_stock, d.price) < (not cur.in_stock, cur.price):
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


# ============================================================================
# agent.sources.base: Common interface for deal sources. Add a source = subclass Source and register it.
# ============================================================================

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


# ============================================================================
# agent.sources.bestbuy: Best Buy Products API (free key): https://bestbuyapis.github.io/api-documentation/
# ============================================================================

SHOW = "sku,name,salePrice,regularPrice,upc,image,url,onlineAvailability,manufacturer,onSale"


class BestBuySource(Source):
    name = "bestbuy"
    required_env = ("BESTBUY_API_KEY",)

    def search(self, query, category, limit):
        terms = "&".join(f"search={quote(w)}" for w in query.split())
        url = (f"https://api.bestbuy.com/v1/products(({terms})&onSale=true)"
               f"?apiKey={self.cfg.env('BESTBUY_API_KEY')}&format=json&pageSize={min(limit, 100)}"
               f"&sort=percentSavings.dsc&show={SHOW}")
        data = get_json(url, min_interval=0.3)
        return [d for d in (self._parse(p, category) for p in data.get("products", [])) if d]

    @staticmethod
    def _parse(p: dict, category: str) -> Deal | None:
        price = to_float(p.get("salePrice"))
        if not price or not p.get("name"):
            return None
        return Deal(source="bestbuy", retailer="Best Buy", title=p["name"], price=price,
                    list_price=to_float(p.get("regularPrice")), brand=p.get("manufacturer") or "",
                    category=category, upc=str(p.get("upc") or ""), image_url=p.get("image") or "",
                    url=p.get("url") or "", in_stock=bool(p.get("onlineAvailability", True)))


# ============================================================================
# agent.sources.walmart: Walmart Affiliate (Impact) Product API: requests are RSA-signed.
# ============================================================================

ENDPOINT = "https://developer.api.walmart.com/api-proxy/service/affil/product/v2/search"


def sign_headers(consumer_id: str, key_version: str, private_key_pem: bytes, timestamp_ms: int | None = None) -> dict:
    ts = str(timestamp_ms or int(time.time() * 1000))
    to_sign = {"WM_CONSUMER.ID": consumer_id, "WM_CONSUMER.INTIMESTAMP": ts, "WM_SEC.KEY_VERSION": key_version}
    canonical = "".join(f"{to_sign[k]}\n" for k in sorted(to_sign))
    key = serialization.load_pem_private_key(private_key_pem, password=None)
    sig = key.sign(canonical.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return {**to_sign, "WM_SEC.AUTH_SIGNATURE": base64.b64encode(sig).decode()}


class WalmartSource(Source):
    name = "walmart"
    required_env = ("WALMART_CONSUMER_ID", "WALMART_PRIVATE_KEY_PATH")

    def available(self):
        return super().available() and Path(self.cfg.path(self.cfg.env("WALMART_PRIVATE_KEY_PATH"))).exists()

    def search(self, query, category, limit):
        pem = Path(self.cfg.path(self.cfg.env("WALMART_PRIVATE_KEY_PATH"))).read_bytes()
        headers = sign_headers(self.cfg.env("WALMART_CONSUMER_ID"), self.cfg.env("WALMART_KEY_VERSION") or "1", pem)
        headers["Accept"] = "application/json"
        data = get_json(ENDPOINT, headers=headers, params={"query": query, "numItems": min(limit, 25)}, min_interval=0.5)
        return [d for d in (self._parse(i, category) for i in data.get("items", [])) if d]

    @staticmethod
    def _parse(i: dict, category: str) -> Deal | None:
        price, msrp = to_float(i.get("salePrice")), to_float(i.get("msrp"))
        if not price or not i.get("name"):
            return None
        if msrp and msrp <= price:  # not on sale
            return None
        return Deal(source="walmart", retailer="Walmart", title=i["name"], price=price, list_price=msrp,
                    brand=i.get("brandName") or "", category=category, upc=str(i.get("upc") or ""),
                    image_url=i.get("largeImage") or i.get("mediumImage") or "",
                    url=i.get("productTrackingUrl") or i.get("productUrl") or "",
                    in_stock=str(i.get("stock", "Available")).lower().startswith("avail"))


# ============================================================================
# agent.sources.redcircle: Target (and other retailers) through the licensed RedCircle API: https://docs.trajectdata.com/redcircleapi
# ============================================================================

class RedCircleSource(Source):
    name = "redcircle"
    required_env = ("REDCIRCLE_API_KEY",)

    def search(self, query, category, limit):
        params = {"api_key": self.cfg.env("REDCIRCLE_API_KEY"), "type": "search", "search_term": query}
        zip_code = self.cfg.get("store", "location", "zip", default="")
        if zip_code:
            params["customer_zipcode"] = zip_code
        data = get_json("https://api.redcircleapi.com/request", params=params, min_interval=0.5)
        results = data.get("search_results", [])[:limit]
        return [d for d in (self._parse(r, category) for r in results) if d]

    @staticmethod
    def _parse(r: dict, category: str) -> Deal | None:
        product, offer = r.get("product") or {}, (r.get("offers") or {}).get("primary") or {}
        price = to_float(offer.get("price"))
        listed = to_float(offer.get("regular_price") or offer.get("list_price") or offer.get("was_price"))
        if not price or not product.get("title") or (listed and listed <= price):
            return None
        return Deal(source="redcircle", retailer="Target", title=product["title"], price=price, list_price=listed,
                    brand=product.get("brand") or "", category=category,
                    upc=str(product.get("upc") or product.get("gtin") or ""),
                    image_url=product.get("main_image") or "", url=product.get("link") or "")


# ============================================================================
# agent.sources.slickdeals: Slickdeals RSS search feed. Headline-only LEADS: no UPC, price read from the title.
# ============================================================================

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


# ============================================================================
# agent.sources.instore: In-store finds you type in (phone-friendly CSV), scored exactly like online deals.
# ============================================================================

INSTORE_COLUMNS = ["store", "location", "item", "brand", "category", "upc", "shelf_price",
           "clearance_price", "quantity", "size", "color", "image_path", "notes"]


def write_template(path: Path) -> bool:
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(INSTORE_COLUMNS)
        w.writerow(["Walmart", "Main St, Springfield", "Barbie Dreamhouse Playset", "Barbie", "dolls",
                    "887961000000", "99.00", "49.00", "3", "", "", "", "EXAMPLE ROW - delete me"])
    return True


class InStoreSource(Source):
    name = "instore"

    @property
    def path(self) -> Path:
        return self.cfg.path(self.cfg.get("sources", "instore_csv", default="data/instore_finds.csv"))

    def available(self):
        return self.path.exists()

    def collect(self) -> list[Deal]:
        deals = []
        with self.path.open(newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if "EXAMPLE ROW" in (row.get("notes") or "") or not (row.get("item") or "").strip():
                    continue
                shelf, clearance = to_float(row.get("shelf_price")), to_float(row.get("clearance_price"))
                price = clearance or shelf
                if not price:
                    continue
                cat = (row.get("category") or "").strip()
                if cat not in self.cfg.categories:
                    cat = classify(f"{row['item']} {row.get('brand', '')}", self.cfg.categories)
                qty = to_float(row.get("quantity"))
                deals.append(Deal(
                    source="instore", retailer=(row.get("store") or "In-store").strip(), title=row["item"].strip(),
                    price=price, list_price=shelf if clearance and shelf and shelf > clearance else None,
                    brand=(row.get("brand") or "").strip(), category=cat, upc=(row.get("upc") or "").strip(),
                    channel="in-store", location=(row.get("location") or "").strip(),
                    quantity_seen=int(qty) if qty else None, size=(row.get("size") or "").strip(),
                    color=(row.get("color") or "").strip(), image_url="",
                    notes=((row.get("notes") or "") + (f" photo:{row['image_path']}" if row.get("image_path") else "")).strip()))
        log.info("instore: %d rows from %s", len(deals), self.path)
        return deals


# ============================================================================
# agent.market.ebay: eBay resale prices.
# ============================================================================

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


# ============================================================================
# agent.market.keepa: Keepa: Amazon price and sales rank by UPC/EAN. https://keepa.com/#!discuss/t/product-object/116
# ============================================================================

AMAZON, NEW, SALES_RANK = 0, 1, 3  # indexes into stats.current / stats.avg90


def _cents(arr, idx) -> float | None:
    try:
        v = arr[idx]
    except (TypeError, IndexError):
        return None
    return round(v / 100, 2) if isinstance(v, (int, float)) and v > 0 else None


def parse_product(product: dict) -> dict:
    stats = product.get("stats") or {}
    cur, avg = stats.get("current") or [], stats.get("avg90") or []
    price = _cents(avg, AMAZON) or _cents(avg, NEW) or _cents(cur, AMAZON) or _cents(cur, NEW)  # 90-day average resists spikes
    rank = cur[SALES_RANK] if len(cur) > SALES_RANK and isinstance(cur[SALES_RANK], int) and cur[SALES_RANK] > 0 else None
    out = {}
    if price:
        out["amazon_price"] = price
    if rank:
        out["sales_rank"] = rank
    return out


class KeepaMarket:
    name = "keepa"
    required_env = ("KEEPA_API_KEY",)

    def __init__(self, cfg):
        self.cfg = cfg

    def available(self) -> bool:
        return bool(self.cfg.env("KEEPA_API_KEY"))

    def lookup(self, deal: Deal) -> dict:
        if not deal.upc:
            return {}
        data = get_json("https://api.keepa.com/product", min_interval=1.0,
                        params={"key": self.cfg.env("KEEPA_API_KEY"), "domain": 1, "code": deal.upc, "stats": 90})
        products = data.get("products") or []
        return parse_product(products[0]) if products else {}


# ============================================================================
# agent.safety: CPSC recall screening (https://www.saferproducts.gov/RestWebServices/Recall).
# ============================================================================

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


# ============================================================================
# agent.history: SQLite memory of deals already seen, so repeat runs surface only what is new or cheaper.
# ============================================================================

class History:
    """A deal is hidden from today's report only when it was seen on an EARLIER day at the same price AND its
    resale lookup finished then. Same-day reruns show everything, and deals that never got a lookup stay eligible."""

    def __init__(self, path: Path, today: str | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.today = today or date.today().isoformat()
        self.db = sqlite3.connect(str(path))
        self.db.execute("""CREATE TABLE IF NOT EXISTS seen (
            deal_id TEXT PRIMARY KEY, title TEXT, retailer TEXT, first_seen TEXT, last_seen TEXT,
            last_price REAL, lowest_price REAL, resolved INTEGER NOT NULL DEFAULT 1)""")
        try:
            self.db.execute("ALTER TABLE seen ADD COLUMN resolved INTEGER NOT NULL DEFAULT 1")
        except sqlite3.OperationalError:
            pass  # column already exists
        self._settled: set[str] = set()

    def annotate(self, deals: list[Deal]) -> None:
        for d in deals:
            row = self.db.execute("SELECT last_price, last_seen, resolved FROM seen WHERE deal_id=?", (d.deal_id,)).fetchone()
            d.seen_before = row is not None
            d.prev_price = row[0] if row else None
            if row and row[2] and str(row[1])[:10] != self.today:
                self._settled.add(d.deal_id)

    def is_settled(self, deal: Deal) -> bool:
        """Seen on an earlier day, resale lookup completed, and the price has not changed."""
        return deal.deal_id in self._settled and deal.prev_price == deal.price

    def record(self, deals: list[Deal], resolved_ids: set[str] | None = None) -> None:
        stamp = now_iso()
        resolved_ids = set() if resolved_ids is None else resolved_ids
        for d in deals:
            self.db.execute("""INSERT INTO seen (deal_id, title, retailer, first_seen, last_seen, last_price, lowest_price, resolved)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(deal_id) DO UPDATE SET last_seen=excluded.last_seen, last_price=excluded.last_price,
                lowest_price=MIN(lowest_price, excluded.last_price), resolved=excluded.resolved""",
                            (d.deal_id, d.title, d.retailer, stamp, stamp, d.price, d.price, int(d.deal_id in resolved_ids)))
        self.db.commit()

    def close(self):
        self.db.close()


# ============================================================================
# agent.sample: Built-in fake data so you can try the whole pipeline with no API keys:  python shopping_agent.py scan --sample
# ============================================================================

# title, retailer, brand, category, price, list, upc, ebay_price, amazon_price, rank, in_stock, channel
_ROWS = [
    ("Barbie Dreamhouse Playset with Pool", "Walmart", "Barbie", "dolls", 49.00, 99.00, "887961000012", 109.0, 119.0, 2400, True, "online"),
    ("Barbie Dreamhouse Playset with Pool", "Target", "Barbie", "dolls", 62.00, 99.00, "887961000012", 109.0, 119.0, 2400, True, "online"),
    ("Baby Alive Doll Bottle Set", "Best Buy", "Baby Alive", "dolls", 19.00, 24.00, "630509000021", 22.0, 24.0, 15000, True, "online"),
    ("Giant Teddy Bear Plush 24 inch", "Walmart", "Vermont", "plush", 12.00, 25.00, "811111000033", 31.0, 29.0, 30000, True, "online"),
    ("Remote Control Monster Truck 1:16", "Best Buy", "Maisto", "toy_cars", 35.00, 70.00, "090159000044", 62.0, 68.0, 9000, True, "online"),
    ("Christmas LED Star Projector Light", "Target", "Brightown", "christmas", 14.00, 30.00, "850001000055", 28.0, 26.0, 7000, True, "online"),
    ("Christmas Glass Ornament Set 24 pc", "Walmart", "Sterling", "christmas", 9.00, 20.00, "850001000066", 19.0, 18.0, 40000, False, "online"),
    ("Mens Air Max Running Sneakers", "Walmart", "Nike", "sneakers", 55.00, 110.00, "195000000077", 95.0, 99.0, 5000, True, "online"),
    ("Womens Hooded Puffer Winter Coat", "Target", "Wild Fable", "outerwear", 39.00, 120.00, "", 80.0, None, None, True, "online"),
    ("Mens Fleece Pullover Hoodie", "Walmart", "George", "apparel", 9.00, 25.00, "", 24.0, None, None, True, "in-store"),
    ("Recalled Baby Rocker Seat", "Walmart", "SafeNest", "toys", 20.00, 60.00, "850001000088", 70.0, 72.0, 6000, True, "online"),
    ("Kids Building Blocks 500 pc at Walmart", "Slickdeals", "", "toys", 11.00, None, "", None, None, None, True, "online"),
    ("Winter Knit Beanie Hat", "Target", "Goodfellow", "apparel", 5.00, 12.00, "", None, None, None, True, "online"),
]


class SampleSource:
    name = "sample"

    def __init__(self, cfg):
        self.cfg = cfg

    def available(self) -> bool:
        return True

    def missing_env(self) -> list[str]:
        return []

    def collect(self) -> list[Deal]:
        out = []
        for title, retailer, brand, cat, price, lst, upc, *_rest, stock, channel in _ROWS:
            src = "slickdeals" if retailer == "Slickdeals" else "sample"
            out.append(Deal(source=src, retailer="Walmart" if src == "slickdeals" else retailer, title=title, price=price,
                            list_price=lst, brand=brand, category=cat, upc=upc, in_stock=stock, channel=channel,
                            location="Sample Store #1" if channel == "in-store" else "",
                            url=f"https://example.com/{upc or 'item'}", size="S, M, L" if cat in ("apparel", "outerwear") else ""))
        return out


class SampleMarket:
    name = "sample-market"

    def __init__(self, cfg):
        self.lookup_table = {r[0]: r for r in _ROWS}

    def available(self) -> bool:
        return True

    def lookup(self, deal: Deal) -> dict:
        row = self.lookup_table.get(deal.title)
        if not row or row[7] is None:
            return {}
        out = {"ebay_price": row[7], "ebay_count": 45, "ebay_kind": "sold"}
        if row[8]:
            out["amazon_price"] = row[8]
        if row[9]:
            out["sales_rank"] = row[9]
        return out


class SampleRecalls:
    enabled = True

    def check(self, deal: Deal):
        return "Sample recall notice (demo only)" if "Recalled" in deal.title else None


# ============================================================================
# agent.listing: Original product copy and listing fields built from facts (brand, category, size), not retailer text.
# ============================================================================

_RETAILER_TAIL = re.compile(r"\s+(?:at|@|from)\s+[A-Z][\w&'. -]{1,25}$")
_JUNK = re.compile(r"\b(?:free shipping|w/ ?prime|clearance|save \d+%|deal|today only)\b", re.I)


def listing_clean_title(deal: Deal, limit: int = 80) -> str:
    t = _RETAILER_TAIL.sub("", deal.title.strip())
    t = re.sub(r"\s+", " ", _JUNK.sub("", t)).strip(" -|,")
    if deal.brand and deal.brand.lower() not in t.lower():
        t = f"{deal.brand} {t}"
    return t[:limit].rstrip()


def listing_size_list(deal: Deal) -> list[str]:
    return [s.strip() for s in re.split(r"[;,/|]", deal.size) if s.strip()][:30]


def listing_sku(deal: Deal) -> str:
    return re.sub(r"\D", "", deal.upc) or f"SA-{deal.deal_id.upper()}"


def listing_slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").upper()


_INTRO = {
    "toy": "A fun gift idea for kids: {t}. A great pick for birthdays, holidays and everyday play.",
    "seasonal": "Add some holiday cheer with {t}. Easy to gift, easy to enjoy all season.",
    "footwear": "Comfortable everyday style: {t}. Pick your size from the options on this page.",
    "apparel": "Easy, comfortable layers for the season: {t}. Choose your size from the options on this page.",
}
_NOTE = {"toy": "Please check the manufacturer's age recommendation on the package before gifting.",
         "footwear": "Sizing can vary by brand. Check the size chart if you are between sizes."}


def listing_description_html(deal: Deal, cfg: Config) -> str:
    kind = cfg.kind_of(deal.category)
    title = listing_clean_title(deal)
    facts = [("Brand", deal.brand), ("Category", cfg.label_of(deal.category)), ("Color", deal.color),
             ("Sizes", ", ".join(listing_size_list(deal))), ("Condition", "New")]
    items = "".join(f"<li><strong>{k}:</strong> {html.escape(v)}</li>" for k, v in facts if v)
    parts = [f"<p>{html.escape(_INTRO.get(kind, _INTRO['seasonal']).format(t=title))}</p>", f"<ul>{items}</ul>"]
    if kind in _NOTE:
        parts.append(f"<p>{html.escape(_NOTE[kind])}</p>")
    return "".join(parts)


def listing_seo(deal: Deal, cfg: Config) -> dict:
    store = cfg.get("store", "name", default="")
    title = listing_clean_title(deal, 60)
    text = re.sub(r"<[^>]+>", " ", listing_description_html(deal, cfg))
    return {"title": f"{title} | {store}"[:70] if store else title[:70],
            "description": re.sub(r"\s+", " ", text).strip()[:155]}


def listing_tags(deal: Deal, cfg: Config) -> list[str]:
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


# ============================================================================
# agent.reports.excel: Sortable, filterable Excel workbook, and reading your Y/N approvals back for `upload`.
# ============================================================================

H_APPROVED, H_QTY, H_ID = "approved", "qty", "deal_id"
MONEY, PCT = '"$"#,##0.00', "0%"

# (header, width, number format, getter)
COLUMNS = [
    (H_APPROVED, 10, None, lambda d, cfg: "N"),
    (H_QTY, 6, None, lambda d, cfg: 1),
    ("status", 12, None, lambda d, cfg: d.status),
    ("category", 18, None, lambda d, cfg: cfg.label_of(d.category)),
    ("title", 52, None, lambda d, cfg: d.title),
    ("brand", 14, None, lambda d, cfg: d.brand),
    ("retailer", 14, None, lambda d, cfg: d.retailer),
    ("online/in-store", 11, None, lambda d, cfg: d.channel),
    ("location", 20, None, lambda d, cfg: d.location),
    ("buy price", 10, MONEY, lambda d, cfg: d.price),
    ("list price", 10, MONEY, lambda d, cfg: d.list_price),
    ("% off", 8, "0.0", lambda d, cfg: d.percent_off),
    ("resale ref", 10, MONEY, lambda d, cfg: d.resale_price),
    ("sell price", 10, MONEY, lambda d, cfg: d.sell_price),
    ("profit", 10, MONEY, lambda d, cfg: d.profit),
    ("roi", 8, PCT, lambda d, cfg: d.roi),
    ("demand", 8, "0", lambda d, cfg: d.demand),
    ("ebay price", 10, MONEY, lambda d, cfg: d.ebay_price),
    ("ebay kind", 8, None, lambda d, cfg: d.ebay_kind),
    ("amazon price", 10, MONEY, lambda d, cfg: d.amazon_price),
    ("sales rank", 10, "#,##0", lambda d, cfg: d.sales_rank),
    ("in stock", 8, None, lambda d, cfg: "yes" if d.in_stock else "NO"),
    ("flags", 28, None, lambda d, cfg: ", ".join(d.flags)),
    ("rejection reasons", 34, None, lambda d, cfg: "; ".join(d.reasons)),
    ("previous price", 10, MONEY, lambda d, cfg: d.prev_price),
    ("link", 8, None, lambda d, cfg: d.url),
    ("image", 8, None, lambda d, cfg: d.image_url),
    ("upc", 14, None, lambda d, cfg: d.upc),
    (H_ID, 14, None, lambda d, cfg: d.deal_id),
    ("checked", 18, None, lambda d, cfg: d.checked_at),
]
HEADERS = [c[0] for c in COLUMNS]


def _sheet_title(name: str, used: set[str]) -> str:
    base = re.sub(r"[\\/*?:\[\]]", "", name)[:28] or "Other"
    title, n = base, 2
    while title in used:
        title, n = f"{base}{n}", n + 1
    used.add(title)
    return title


def _fill_sheet(ws, deals: list[Deal], cfg) -> None:
    ws.append(HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F3864")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 30
    link_cols = {HEADERS.index("link") + 1, HEADERS.index("image") + 1}
    for d in deals:
        ws.append([c[3](d, cfg) for c in COLUMNS])
        row = ws.max_row
        for col in link_cols:
            cell = ws.cell(row=row, column=col)
            if cell.value:
                cell.hyperlink, cell.value = cell.value, "open"
                cell.font = Font(color="0563C1", underline="single")
    for i, (header, width, fmt, _) in enumerate(COLUMNS, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
        if fmt:
            for row in range(2, ws.max_row + 1):
                ws.cell(row=row, column=i).number_format = fmt
    last = max(ws.max_row, 2)
    ws.freeze_panes = "F2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{last}"
    dv = DataValidation(type="list", formula1='"Y,N"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"A2:A{last}")
    roi_col = get_column_letter(HEADERS.index("roi") + 1)
    ws.conditional_formatting.add(f"{roi_col}2:{roi_col}{last}", CellIsRule(
        operator="greaterThanOrEqual", formula=["0.5"], fill=PatternFill("solid", bgColor="C6EFCE")))
    ws.conditional_formatting.add(f"A2:{get_column_letter(len(COLUMNS))}{last}", FormulaRule(
        formula=['$C2="REJECTED"'], font=Font(color="9C0006"), fill=PatternFill("solid", bgColor="FFC7CE")))
    ws.conditional_formatting.add(f"A2:{get_column_letter(len(COLUMNS))}{last}", FormulaRule(
        formula=['$C2="REVIEW"'], fill=PatternFill("solid", bgColor="FFEB9C")))


def write_excel(deals: list[Deal], cfg, path: Path, result=None) -> Path:
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    counts = {s: sum(1 for d in deals if d.status == s) for s in ("APPROVABLE", "REVIEW", "REJECTED")}
    rows = [
        ("Shopping Agent report", date.today().isoformat()),
        ("", ""),
        ("Approvable (passed all rules)", counts["APPROVABLE"]),
        ("Review (not enough market data)", counts["REVIEW"]),
        ("Rejected", counts["REJECTED"]),
        ("Hidden (seen before, price unchanged)", getattr(result, "hidden_seen", 0)),
        ("Sources skipped (no key)", ", ".join(getattr(result, "skipped_sources", [])) or "none"),
        ("", ""),
        ("Rules used", ""),
        ("Minimum ROI", cfg.get("scoring", "min_roi")), ("Minimum profit ($)", cfg.get("scoring", "min_profit")),
        ("Shopify fee", f"{cfg.get('scoring', 'shopify_fee_pct')} + ${cfg.get('scoring', 'shopify_fee_fixed')}"),
        ("Buy-side sales tax", cfg.get("scoring", "buy_tax_rate")),
        ("Resale basis", cfg.get("scoring", "resale_basis")),
        ("", ""),
        ("How to use", ""),
        ("1.", "Filter/sort any sheet with the header arrows. Same deals appear on 'All Deals' and on each category sheet."),
        ("2.", "In column A set approved = Y for deals you will buy. Set qty (units per size/variant) in column B."),
        ("3.", "Save the file, then run:  python shopping_agent.py upload   (creates DRAFT products only)."),
        ("4.", "REJECTED rows are blocked from upload. REVIEW rows have no resale data: check prices yourself first."),
        ("5.", "Flags: BRAND_CAUTION / VERIFY_SOURCING = confirm you may resell; LEAD_ONLY = headline only, verify it; "
               "MARKET_APPROX = resale matched by title not barcode."),
    ]
    for r in rows:
        summary.append(list(r))
    summary.column_dimensions["A"].width = 42
    summary.column_dimensions["B"].width = 110
    summary["A1"].font = Font(bold=True, size=14)
    for r in (9, 16):
        summary.cell(row=r, column=1).font = Font(bold=True)

    used = {"Summary"}
    _fill_sheet(wb.create_sheet(_sheet_title("All Deals", used)), deals, cfg)
    for key, cat in cfg.categories.items():
        subset = [d for d in deals if d.category == key]
        if subset:
            _fill_sheet(wb.create_sheet(_sheet_title(cat.get("label", key), used)), subset, cfg)
    other = [d for d in deals if d.category not in cfg.categories]
    if other:
        _fill_sheet(wb.create_sheet(_sheet_title("Other", used)), other, cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def read_approvals(path: Path) -> dict[str, int]:
    """deal_id -> quantity, for every row you marked approved = Y on any sheet."""
    wb = load_workbook(path, data_only=True)
    approved: dict[str, int] = {}
    for ws in wb.worksheets:
        header = [c.value for c in ws[1]] if ws.max_row else []
        if H_ID not in header or H_APPROVED not in header:
            continue
        i_id, i_ok = header.index(H_ID), header.index(H_APPROVED)
        i_qty = header.index(H_QTY) if H_QTY in header else None
        for row in ws.iter_rows(min_row=2, values_only=True):
            if row[i_id] and str(row[i_ok] or "").strip().lower() in ("y", "yes", "1", "true"):
                try:
                    qty = int(row[i_qty]) if i_qty is not None and row[i_qty] else 1
                except (TypeError, ValueError):
                    qty = 1
                approved[str(row[i_id])] = max(qty, 1)
    return approved


# ============================================================================
# agent.reports.word: Readable Word summary of the best deals, with thumbnails when the image URLs can be fetched.
# ============================================================================

def fetch_thumbnail(url: str, cache_dir: Path, deal_id: str) -> Path | None:
    if not url:
        return None
    target = cache_dir / f"{deal_id}.jpg"
    if target.exists():
        return target
    try:
        r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200 or len(r.content) > 3_000_000:
            return None
        from PIL import Image
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        img.thumbnail((260, 260))
        cache_dir.mkdir(parents=True, exist_ok=True)
        img.save(target, "JPEG", quality=80)
        return target
    except Exception as exc:
        log.debug("thumbnail failed for %s: %s", url, exc)
        return None


def _money(v) -> str:
    return "n/a" if v is None else f"${v:,.2f}"


def write_word(deals: list[Deal], cfg, path: Path, result=None) -> Path:
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(10)
    doc.add_heading(f"Top Deals - {date.today():%B %d, %Y}", 0)
    counts = {s: sum(1 for d in deals if d.status == s) for s in ("APPROVABLE", "REVIEW", "REJECTED")}
    doc.add_paragraph(
        f"{counts['APPROVABLE']} approvable, {counts['REVIEW']} need review, {counts['REJECTED']} rejected. "
        f"Rules: ROI at least {cfg.get('scoring', 'min_roi', default=0):.0%}, profit at least "
        f"${cfg.get('scoring', 'min_profit', default=0):g} after Shopify fees, shipping and tax. "
        "Mark approvals in the Excel file, then run the upload command.")

    top = [d for d in deals if d.status == "APPROVABLE"][: cfg.get("reports", "top_n_word", default=25)]
    doc.add_heading("Best opportunities (by profit)", 1)
    embed = cfg.get("reports", "embed_images", default=True)
    cache = path.parent.parent / "cache" / "images"
    if not top:
        doc.add_paragraph("No deals passed every rule today.")
    else:
        table = doc.add_table(rows=1, cols=5)
        table.style = "Light Grid Accent 1"
        for cell, text in zip(table.rows[0].cells, ["", "Deal", "Buy > Sell", "Profit / ROI", "Where"]):
            cell.text = text
        for d in top:
            cells = table.add_row().cells
            thumb = fetch_thumbnail(d.image_url, cache, d.deal_id) if embed else None
            if thumb:
                cells[0].paragraphs[0].add_run().add_picture(str(thumb), width=Inches(0.9))
            para = cells[1].paragraphs[0]
            para.add_run(d.title).bold = True
            para.add_run(f"\n{cfg.label_of(d.category)}" + (f" | {d.brand}" if d.brand else ""))
            if d.flags:
                para.add_run("\nFlags: " + ", ".join(d.flags)).italic = True
            cells[2].text = f"{_money(d.price)} > {_money(d.sell_price)}" + (
                f"\n{d.percent_off:.0f}% off retail" if d.percent_off else "")
            cells[3].text = f"{_money(d.profit)}\nROI {d.roi:.0%}" + (
                f"\nDemand {d.demand:.0f}/100" if d.demand is not None else "")
            where = f"{d.retailer} ({d.channel})" + (f"\n{d.location}" if d.location else "")
            cells[4].text = where + (f"\n{d.url}" if d.url else "")

    review = [d for d in deals if d.status == "REVIEW"]
    if review:
        doc.add_heading("Needs a manual price check", 1)
        for d in review[:20]:
            doc.add_paragraph(f"{d.title} - {d.retailer} at {_money(d.price)} ({', '.join(d.flags)})", style="List Bullet")

    rejected = [d for d in deals if d.status == "REJECTED"][: cfg.get("reports", "rejected_in_word", default=40)]
    if rejected:
        doc.add_heading("Appendix: rejected and why", 1)
        for d in rejected:
            doc.add_paragraph(f"{d.title} - {d.retailer} at {_money(d.price)}: {'; '.join(d.reasons)}", style="List Bullet")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


# ============================================================================
# agent.reports.emailer: Email the daily reports through Gmail SMTP (needs an app password, not your normal password).
# ============================================================================

def send_report(cfg, subject: str, body: str, attachments: list[Path]) -> bool:
    user, pwd, to = cfg.env("GMAIL_ADDRESS"), cfg.env("GMAIL_APP_PASSWORD"), cfg.env("REPORT_TO") or cfg.env("GMAIL_ADDRESS")
    if not (user and pwd and to):
        log.warning("email skipped: set GMAIL_ADDRESS, GMAIL_APP_PASSWORD and REPORT_TO in .env")
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = user, to, subject
    msg.set_content(body)
    for p in attachments:
        if p and Path(p).exists():
            ctype = "vnd.openxmlformats-officedocument." + ("spreadsheetml.sheet" if str(p).endswith("xlsx") else "wordprocessingml.document")
            msg.add_attachment(Path(p).read_bytes(), maintype="application", subtype=ctype, filename=Path(p).name)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
            smtp.login(user, pwd)
            smtp.send_message(msg)
        log.info("report emailed to %s", to)
        return True
    except Exception as exc:
        log.error("email failed: %s", exc)
        return False


# ============================================================================
# agent.shopify: Create DRAFT products in Shopify through the Admin GraphQL API (productSet).
# ============================================================================

PRODUCT_SET = """mutation($input: ProductSetInput!) {
  productSet(input: $input, synchronous: true) {
    product { id handle title status }
    userErrors { field message }
  }
}"""
FIND_VARIANT = """query($q: String!) {
  productVariants(first: 1, query: $q) { nodes { id sku barcode product { id title handle } } }
}"""
FIND_COLLECTION = 'query($q: String!) { collections(first: 1, query: $q) { nodes { id title } } }'
CREATE_COLLECTION = """mutation($input: CollectionInput!) {
  collectionCreate(input: $input) { collection { id } userErrors { field message } }
}"""
LOCATIONS = "query { locations(first: 20) { nodes { id name isActive } } }"
LOG_COLUMNS = ["uploaded_at", "deal_id", "product_id", "handle", "title", "sell_price", "buy_price", "qty",
                "barcode", "needs_own_photos", "admin_url"]


class ShopifyError(Exception):
    pass


class ShopifyClient:
    """Two ways to authenticate (use either):
    - Dev Dashboard app (new stores/apps): SHOPIFY_CLIENT_ID + SHOPIFY_CLIENT_SECRET. A token is requested
      automatically and renewed before its 24-hour expiry.
    - Older admin-created custom app: SHOPIFY_ADMIN_TOKEN (shpat_...), which never expires."""

    def __init__(self, cfg, dry_run: bool = False):
        self.cfg, self.dry_run = cfg, dry_run
        domain = cfg.env("SHOPIFY_STORE_DOMAIN").replace("https://", "").strip("/")
        self.domain = domain if (not domain or "." in domain) else f"{domain}.myshopify.com"
        self.static_token = cfg.env("SHOPIFY_ADMIN_TOKEN")
        self.client_id, self.client_secret = cfg.env("SHOPIFY_CLIENT_ID"), cfg.env("SHOPIFY_CLIENT_SECRET")
        self.version = cfg.get("shopify", "api_version", default="2026-10")
        self.barcode_field = "barcodes"
        self._token, self._expires = "", 0.0
        self._location = None
        self._collections: dict[str, str] = {}
        if not dry_run and not (self.domain and (self.static_token or (self.client_id and self.client_secret))):
            raise ShopifyError("Set SHOPIFY_STORE_DOMAIN plus either SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET "
                               "or SHOPIFY_ADMIN_TOKEN in .env (see .env.example and README.md).")

    # --- authentication --------------------------------------------------
    def access_token(self, force_refresh: bool = False) -> str:
        if self.static_token:
            return self.static_token
        if force_refresh or not self._token or time.time() > self._expires - 300:
            try:
                r = request("POST", f"https://{self.domain}/admin/oauth/access_token",
                            headers={"Content-Type": "application/x-www-form-urlencoded"},
                            data={"grant_type": "client_credentials", "client_id": self.client_id,
                                  "client_secret": self.client_secret}, retries=1)
            except HTTPFailure as exc:
                hint = ""
                if "shop_not_permitted" in str(exc):
                    hint = " (the app and the store must belong to the same Shopify organization in the Dev Dashboard)"
                elif "invalid_client" in str(exc) or "401" in str(exc):
                    hint = " (check SHOPIFY_CLIENT_ID / SHOPIFY_CLIENT_SECRET, and that the app is installed on the store)"
                raise ShopifyError(f"could not get a Shopify access token: {exc}{hint}") from exc
            body = r.json()
            self._token, self._expires = body["access_token"], time.time() + int(body.get("expires_in", 86399))
        return self._token

    # --- transport -------------------------------------------------------
    def gql(self, query: str, variables: dict | None = None) -> dict:
        url = f"https://{self.domain}/admin/api/{self.version}/graphql.json"
        for attempt in range(5):
            try:
                body = request("POST", url, json={"query": query, "variables": variables or {}},
                               headers={"X-Shopify-Access-Token": self.access_token(), "Content-Type": "application/json"},
                               min_interval=0.3).json()
            except HTTPFailure as exc:
                if "401" in str(exc) and not self.static_token and attempt == 0:
                    self.access_token(force_refresh=True)  # token expired mid-run
                    continue
                raise
            errors = body.get("errors") or []
            if any((e.get("extensions") or {}).get("code") == "THROTTLED" for e in errors if isinstance(e, dict)):
                sleep(2 * (attempt + 1))
                continue
            if errors:
                raise ShopifyError("; ".join(e.get("message", str(e)) if isinstance(e, dict) else str(e) for e in errors))
            return body["data"]
        raise ShopifyError("Shopify kept throttling the request")

    # --- lookups ---------------------------------------------------------
    def location_id(self) -> str:
        if self.dry_run:
            return "gid://shopify/Location/DRYRUN"
        if not self._location:
            nodes = [n for n in self.gql(LOCATIONS)["locations"]["nodes"] if n.get("isActive")]
            wanted = self.cfg.get("shopify", "location_name", default="")
            pick = next((n for n in nodes if wanted and n["name"].lower() == wanted.lower()), nodes[0] if nodes else None)
            if not pick:
                raise ShopifyError("No active inventory location found (needs read_locations scope).")
            self._location = pick["id"]
        return self._location

    def find_existing(self, sku: str, barcode: str) -> dict | None:
        if self.dry_run:
            return None
        for q in ([f"barcode:{barcode}"] if barcode else []) + [f"sku:{sku}"]:
            nodes = self.gql(FIND_VARIANT, {"q": q})["productVariants"]["nodes"]
            if nodes:
                return nodes[0]
        return None

    def collection_id(self, title: str) -> str | None:
        if not title:
            return None
        if self.dry_run:
            return "gid://shopify/Collection/DRYRUN"
        if title not in self._collections:
            safe = title.replace('"', "")
            nodes = self.gql(FIND_COLLECTION, {"q": f'title:"{safe}"'})["collections"]["nodes"]
            exact = [n for n in nodes if n["title"].lower() == title.lower()]
            if exact:
                self._collections[title] = exact[0]["id"]
            else:
                res = self.gql(CREATE_COLLECTION, {"input": {"title": title}})["collectionCreate"]
                if res["userErrors"]:
                    raise ShopifyError(f"collection '{title}': {res['userErrors']}")
                self._collections[title] = res["collection"]["id"]
        return self._collections[title]

    def product_set(self, payload: dict) -> dict:
        res = self.gql(PRODUCT_SET, {"input": payload})["productSet"]
        if res["userErrors"]:
            raise ShopifyError("; ".join(f"{e['field']}: {e['message']}" for e in res["userErrors"]))
        return res["product"]


def barcode_type(code: str) -> str:
    return {12: "UPC", 13: "EAN"}.get(len(code), "GTIN")


def build_product_input(deal: Deal, qty: int, cfg, location_id: str, collection_id: str | None,
                        barcode_field: str = "barcodes") -> dict:
    kind = cfg.kind_of(deal.category)
    sizes = listing_size_list(deal)
    names = sizes or ["Default Title"]
    opt = "Size" if sizes else "Title"
    weight = float(cfg.get("shopify", "default_weight_oz", kind, default=16))
    compare = compare_at_price(deal, cfg)
    digits = "".join(c for c in deal.upc if c.isdigit())
    base_sku = listing_sku(deal)
    variants = []
    for name in names:
        v = {
            "optionValues": [{"optionName": opt, "name": name}],
            "price": f"{deal.sell_price:.2f}",
            "sku": base_sku if len(names) == 1 else f"{base_sku}-{listing_slug(name)}",
            "inventoryPolicy": "DENY",
            "inventoryItem": {"tracked": True, "cost": f"{deal.price:.2f}",
                              "measurement": {"weight": {"value": weight, "unit": "OUNCES"}}},
            "inventoryQuantities": [{"locationId": location_id, "name": "available", "quantity": qty}],
        }
        if compare:
            v["compareAtPrice"] = f"{compare:.2f}"
        if len(names) == 1 and 8 <= len(digits) <= 14:  # one barcode can't be shared by several size variants
            v[barcode_field] = [{"type": barcode_type(digits), "value": digits}] if barcode_field == "barcodes" else digits
        variants.append(v)
    payload = {
        "title": listing_clean_title(deal),
        "descriptionHtml": listing_description_html(deal, cfg),
        "vendor": deal.brand or cfg.get("store", "name", default=""),
        "productType": cfg.label_of(deal.category),
        "tags": listing_tags(deal, cfg),
        "status": "DRAFT",  # always. You publish by hand after checking photos and price.
        "seo": listing_seo(deal, cfg),
        "productOptions": [{"name": opt, "values": [{"name": n} for n in names]}],
        "variants": variants,
    }
    if collection_id:
        payload["collections"] = [collection_id]
    if cfg.get("shopify", "upload_retailer_images", default=False) and deal.image_url:
        payload["files"] = [{"originalSource": deal.image_url, "contentType": "IMAGE", "alt": listing_clean_title(deal, 120)}]
    return payload


def _logged_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    with path.open(newline="", encoding="utf-8") as f:
        return {r["deal_id"] for r in csv.DictReader(f)}


def _append_log(path: Path, row: dict) -> None:
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLUMNS)
        if new:
            w.writeheader()
        w.writerow(row)


def upload_deals(client: ShopifyClient, cfg, chosen: list[tuple[Deal, int]], run_dir: Path, force: bool = False) -> dict:
    log_path = cfg.path("output", "uploaded_log.csv")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    done, stats = _logged_ids(log_path), {"created": 0, "skipped": 0, "failed": 0}
    store_handle = client.domain.replace(".myshopify.com", "")
    own_photos = not cfg.get("shopify", "upload_retailer_images", default=False)
    photo_todo = []
    for deal, qty in chosen:
        name = deal.title[:50]
        if deal.status == "REJECTED" and not force:
            print(f"  SKIP  {name}: rejected ({'; '.join(deal.reasons)[:60]}). Use --force to override.")
            stats["skipped"] += 1
            continue
        if deal.deal_id in done:
            print(f"  SKIP  {name}: already uploaded (see output/uploaded_log.csv)")
            stats["skipped"] += 1
            continue
        try:
            existing = client.find_existing(listing_sku(deal), "".join(c for c in deal.upc if c.isdigit()))
            if existing:
                print(f"  SKIP  {name}: already in store as '{existing['product']['title']}'")
                stats["skipped"] += 1
                continue
            coll = client.collection_id(cfg.get("categories", deal.category, "shopify_collection", default=""))
            for attempt in (1, 2):
                payload = build_product_input(deal, qty, cfg, client.location_id(), coll, client.barcode_field)
                if client.dry_run:
                    print(f"  DRY   {name}: would create DRAFT '{payload['title']}' at ${deal.sell_price:.2f}, "
                          f"{len(payload['variants'])} variant(s), qty {qty} each")
                    break
                try:
                    product = client.product_set(payload)
                    break
                except ShopifyError as exc:
                    if attempt == 1 and "barcodes" in str(exc) and client.barcode_field == "barcodes":
                        client.barcode_field = "barcode"  # older API version: retry with the old field name
                        continue
                    raise
            if client.dry_run:
                continue
            numeric = product["id"].rsplit("/", 1)[-1]
            admin_url = f"https://admin.shopify.com/store/{store_handle}/products/{numeric}"
            _append_log(log_path, {"uploaded_at": datetime.now().isoformat(timespec="seconds"), "deal_id": deal.deal_id,
                                   "product_id": product["id"], "handle": product["handle"], "title": product["title"],
                                   "sell_price": deal.sell_price, "buy_price": deal.price, "qty": qty,
                                   "barcode": deal.upc, "needs_own_photos": "Y" if own_photos else "N", "admin_url": admin_url})
            if own_photos:
                photo_todo.append((deal.deal_id, product["title"], admin_url))
            print(f"  OK    {name}: draft created -> {admin_url}")
            stats["created"] += 1
            sleep(0.5)
        except Exception as exc:
            log.error("upload failed for %s: %s", name, exc)
            print(f"  FAIL  {name}: {exc}")
            stats["failed"] += 1
    if photo_todo:
        todo = run_dir / "photos_todo.csv"
        with todo.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if todo.stat().st_size == 0:
                w.writerow(["deal_id", "title", "admin_url", "TODO"])
            w.writerows([(*t, "add your own product photos, then publish") for t in photo_todo])
        print(f"\nPhotos still needed for {len(photo_todo)} products: {todo}")
    print(f"\nDone: {stats['created']} drafts created, {stats['skipped']} skipped, {stats['failed']} failed."
          + ("" if client.dry_run else " Nothing is live until you publish in Shopify."))
    return stats


# ============================================================================
# agent.selection: Which deals to promote: the ones you approved, else the best approvable ones.
# ============================================================================

def select_deals(cfg, run_dir: Path, top_n: int | None = None, limit: int | None = None, default_top: int = 10) -> list[Deal]:
    """top_n: an explicit 'feature the best N' request (ignores approvals).
    Otherwise: the deals you approved, or the best approvable ones if you approved none; `limit` caps either list."""
    deals = load_deals(run_dir / "deals.json")
    if top_n:
        return [d for d in deals if d.status == "APPROVABLE"][:top_n]
    xlsx = sorted(run_dir.glob("deals_*.xlsx"))
    approved = read_approvals(xlsx[-1]) if xlsx else {}
    picks = [d for d in deals if d.deal_id in approved and d.status != "REJECTED"]
    picks = picks or [d for d in deals if d.status == "APPROVABLE"][:default_top]
    return picks[:limit] if limit else picks


def product_links(cfg) -> dict[str, dict]:
    """deal_id -> {url, handle} for products already created in Shopify."""
    path = cfg.path("output", "uploaded_log.csv")
    site = cfg.get("store", "website", default="").rstrip("/")
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as f:
        return {r["deal_id"]: {"url": f"{site}/products/{r['handle']}", "handle": r["handle"]} for r in csv.DictReader(f)}


# ============================================================================
# agent.promo.content: Truthful, ready-to-post copy for each platform. No fake urgency, no invented 'was' prices, no fake reviews.
# ============================================================================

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
    kind, title = cfg.kind_of(deal.category), listing_clean_title(deal, 70)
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
    kind, title, store = cfg.kind_of(deal.category), listing_clean_title(deal, 60), cfg.get("store", "name", default="")
    label, price = cfg.label_of(deal.category), f"${deal.sell_price:,.2f}" if deal.sell_price else ""
    return [
        {"angle": "product", "headline": short(title, 30), "description": short(f"{BENEFIT.get(kind, '')} Shop {store} today.", 90)},
        {"angle": "price", "headline": short(f"{label} from {price}", 30), "description": short(f"{title}. Order online at {store}.", 90)},
        {"angle": "gift", "headline": short(f"Gift idea: {label}", 30), "description": short(f"Find a gift they will use. {title}.", 90)},
    ]


# ============================================================================
# agent.promo.generate: `python shopping_agent.py promo`: website copy, social captions, ad copy, Google Shopping feed, 30-day calendar.
# ============================================================================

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
    rows = [[d.deal_id, listing_clean_title(d), p, caps[d.deal_id][p]["text"], caps[d.deal_id][p]["note"]]
            for d in deals for p in PLATFORMS]
    _write_csv(out / "social_captions.csv", ["deal_id", "product", "platform", "caption", "format_note"], rows)
    md = ["# Social captions (copy, paste, post)\n"]
    for d in deals:
        md.append(f"## {listing_clean_title(d)}  ({d.deal_id})\n")
        for p in PLATFORMS:
            md.append(f"**{DISPLAY[p]}**  _{caps[d.deal_id][p]['note']}_\n\n```\n{caps[d.deal_id][p]['text']}\n```\n")
    (out / "social_captions.md").write_text("\n".join(md), encoding="utf-8")

    # --- ad copy
    _write_csv(out / "ad_copy.csv", ["deal_id", "product", "angle", "headline (30)", "description (90)"],
               [[d.deal_id, listing_clean_title(d), a["angle"], a["headline"], a["description"]] for d in deals for a in ad_variants(d, cfg)])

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
        s = listing_seo(d, cfg)
        w.append(f"- **{listing_clean_title(d)}**\n  - SEO title: {s['title']}\n  - Meta description: {s['description']}")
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
        feed.append([listing_sku(d), listing_clean_title(d, 150), re.sub(r"<[^>]+>", " ", listing_description_html(d, cfg)).strip()[:4900],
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
            cal.append([when.isoformat(), times.get(p, "12:00"), p, d.deal_id, listing_clean_title(d),
                        caps[d.deal_id][p]["text"], "vertical video 9:16 (see video plans)" if vertical else "photo or short video", "TO POST"])
    _write_csv(out / "content_calendar.csv", ["date", "time", "platform", "deal_id", "product", "caption", "asset_needed", "status"], cal)
    return out


# ============================================================================
# agent.video.plans: Short-form video shot lists and scripts, plus optional photo slideshows (your own photos only).
# ============================================================================

SHOTS = {  # (shot type, seconds, on-screen text, voiceover)
    "toy": [("Hook: product in hand, big smile", 2, "Gift idea!", "Looking for a gift kids will actually play with?"),
            ("Unboxing reveal", 3, "Look what's inside", "Open it up and here is what you get."),
            ("Hands-on play demo", 4, "Ready to play", "Here it is in action."),
            ("Detail close-ups of the best parts", 3, "{brand}", "Check out these details."),
            ("Size reference next to a familiar object", 3, "Real size", "This is how big it really is."),
            ("Price card + call to action", 3, "{price} - link in bio", "Find it in our store. Link in bio.")],
    "seasonal": [("Hook: finished display, lights on", 2, "Holiday find", "Want an easy way to add holiday cheer?"),
                 ("Unwrap / unbox", 3, "Just opened", "Here is what comes in the box."),
                 ("Set up step by step (time-lapse)", 4, "Quick setup", "It sets up in minutes."),
                 ("Close-up of detail and finish", 3, "Up close", "Look at the detail."),
                 ("Wrapped as a gift", 3, "Gift-ready", "It makes an easy gift."),
                 ("Price card + call to action", 3, "{price} - link in bio", "Grab it in our store. Link in bio.")],
    "footwear": [("Hook: on-feet walking shot", 2, "Sneaker find", "Check out these sneakers."),
                 ("Side profile and heel", 3, "{brand}", "Clean look from every angle."),
                 ("Sole and tread close-up", 3, "Grip and comfort", "Here is the sole."),
                 ("Lacing and tongue detail", 3, "Details", "Nice details inside and out."),
                 ("Two outfit pairings", 4, "Style it 2 ways", "Easy to style two ways."),
                 ("Price card + call to action", 3, "{price} - link in bio", "Find your size in our store. Link in bio.")],
    "apparel": [("Hook: try-on, turn to camera", 2, "Cozy-season find", "This is the layer you need this winter."),
                ("Fabric close-up (touch the material)", 3, "Soft and warm", "Feel the fabric."),
                ("Tag and size chart", 3, "Sizes in the store", "Check the size options."),
                ("Style it two ways (jeans / joggers)", 4, "Style 2 ways", "Dress it up or down."),
                ("Movement shot (zip up, walk, hood up)", 3, "Easy to wear", "Moves with you."),
                ("Price card + call to action", 3, "{price} - link in bio", "Shop it in our store. Link in bio.")],
}
THUMBS = ["Close-up of the product with big text: the price", "Before-you-buy angle: product next to a hand for scale",
          "Bright background, product centered, 3 words max"]


def _plan_md(deal, cfg, link: str) -> str:
    kind = cfg.kind_of(deal.category)
    price = f"${deal.sell_price:,.2f}"
    shots = SHOTS.get(kind, SHOTS["toy"])
    total = sum(s[1] for s in shots)
    cap = captions(deal, cfg, link)
    lines = [f"# Video plan: {listing_clean_title(deal)}", f"_deal {deal.deal_id} | {price} | {cfg.label_of(deal.category)}_", "",
             "## Vertical cut (TikTok, Instagram Reels, YouTube Shorts, Snapchat Spotlight, Facebook Reels)",
             f"Spec: 1080x1920, 9:16, 30 fps, about {total} seconds, captions on-screen, first 2 seconds = the hook.", "",
             "| # | Shot | Sec | On-screen text | Voiceover |", "|---|------|-----|----------------|-----------|"]
    for i, (shot, sec, text, vo) in enumerate(shots, 1):
        lines.append(f"| {i} | {shot} | {sec} | {text.format(price=price, brand=deal.brand or 'Brand name')} | {vo} |")
    lines += ["", "### Script (read aloud)", "> " + " ".join(s[3] for s in shots), "",
              "## YouTube long cut (16:9, 60-90 seconds)",
              "1. Hook and what it is (0-8s)\n2. Full look: all angles (8-30s)\n3. Details and size/fit (30-55s)\n"
              "4. Who it is for / gift idea (55-70s)\n5. Price and where to buy (70-80s)", "",
              "## Thumbnail ideas"] + [f"- {t}" for t in THUMBS] + ["", "## Captions"]
    for p in ("tiktok", "instagram", "snapchat", "youtube", "facebook"):
        lines += [f"**{DISPLAY[p]}**", "```", cap[p]["text"], "```"]
    times = cfg.get("promo", "best_times", default={}) or {}
    lines += ["", "## Posting times to start with",
              "  ".join(f"{p}: {t}" for p, t in times.items()) + "  (test and adjust using each platform's analytics)",
              "", "## Reminders", "- Film your own footage of the product you actually bought. Do not reuse retailer videos or photos.",
              "- Only state facts you can show: the price, size, what is in the box. No invented discounts or reviews."]
    return "\n".join(lines)


def _font(size: int):
    from PIL import ImageFont
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def render_slideshow(deal, cfg, photos_dir: Path, out_file: Path) -> bool:
    import shutil
    import subprocess
    import tempfile
    from PIL import Image, ImageDraw, ImageOps
    photos = sorted(p for p in photos_dir.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not photos or not shutil.which("ffmpeg"):
        return False
    price = f"${deal.sell_price:,.2f}"
    captions_ = [listing_clean_title(deal, 40)] + [""] * (len(photos) - 1)
    captions_[-1] = f"{price} - link in bio" if len(photos) > 1 else f"{listing_clean_title(deal, 30)} {price}"
    with tempfile.TemporaryDirectory() as tmp:
        for i, (photo, text) in enumerate(zip(photos, captions_), 1):
            img = ImageOps.fit(Image.open(photo).convert("RGB"), (1080, 1920))
            draw = ImageDraw.Draw(img, "RGBA")
            if text:
                draw.rectangle([0, 1560, 1080, 1800], fill=(0, 0, 0, 150))
                draw.text((540, 1680), text, font=_font(64), fill="white", anchor="mm")
            img.save(Path(tmp) / f"f_{i:03d}.png")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", "1/2.5", "-i", str(Path(tmp) / "f_%03d.png"),
               "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", str(out_file)]
        return subprocess.run(cmd).returncode == 0


def generate_video_plans(cfg, run_dir: Path, render: bool = False) -> Path:
    out = run_dir / "video"
    out.mkdir(exist_ok=True)
    deals = select_deals(cfg, run_dir, limit=cfg.get("video", "top_n", default=5))  # approved first, then cap
    links = product_links(cfg)
    index = []
    for d in deals:
        name = f"{d.deal_id}_{listing_slug(listing_clean_title(d, 30))[:30].lower()}.md"
        (out / name).write_text(_plan_md(d, cfg, links.get(d.deal_id, {}).get("url", "")), encoding="utf-8")
        status = "plan only"
        if render:
            ok = render_slideshow(d, cfg, cfg.path("photos", d.deal_id), out / f"{d.deal_id}_slideshow.mp4")
            status = "slideshow rendered" if ok else f"no photos in photos/{d.deal_id}/ (or ffmpeg missing)"
        index.append([d.deal_id, listing_clean_title(d), name, status])
    with (out / "video_index.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["deal_id", "product", "plan_file", "status"], *index])
    return out


# ============================================================================
# agent.pipeline: The daily scan: collect -> dedupe -> remember -> enrich with resale data -> score -> reports.
# ============================================================================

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
    """Look up resale data for the best candidates.
    Returns the ids whose lookups ALL completed. Deals over the limit, or hit by a failed lookup, are not returned,
    so history keeps them eligible for a later run."""
    limit = cfg.get("scoring", "enrich_limit", default=80)
    order = sorted(deals, key=lambda d: (0 if d.channel == "in-store" else 1, -(d.percent_off or 0)))[:limit]
    failures = {m.name: 0 for m in markets}
    complete: set[str] = set()
    for d in order:
        ok = bool(markets)
        for m in markets:
            if failures[m.name] >= 3:
                ok = False
                continue
            try:
                for k, v in m.lookup(d).items():
                    setattr(d, k, v)
                failures[m.name] = 0
            except Exception as exc:
                ok = False
                failures[m.name] += 1
                log.warning("%s lookup failed for %r: %s", m.name, d.title[:40], exc)
                if failures[m.name] >= 3:
                    log.error("%s failed 3 times in a row; skipping it for the rest of this run", m.name)
        if ok:
            complete.add(d.deal_id)
    return complete


def new_run_dir(cfg: Config) -> Path:
    """output/<date>, or <date>_r02, _r03... so a rerun never overwrites an earlier workbook and its approvals."""
    base = cfg.path("output", date.today().isoformat())
    run, n = base, 1
    while (run / "deals.json").exists():
        n += 1
        run = base.with_name(f"{base.name}_r{n:02d}")
    return run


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
            keep = [d for d in deals if not history.is_settled(d)]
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
        history.record(deals, looked_up)
        history.close()
    if dry_run or not make_reports:
        return result

    result.out_dir = new_run_dir(cfg)
    result.out_dir.mkdir(parents=True, exist_ok=True)
    save_deals(deals, result.out_dir / "deals.json")
    result.xlsx = write_excel(deals, cfg, result.out_dir / f"deals_{date.today().isoformat()}.xlsx", result)
    result.docx = write_word(deals, cfg, result.out_dir / f"top_deals_{date.today().isoformat()}.docx", result)
    return result


# ============================================================================
# main: Shopping Agent command line.
# ============================================================================

def setup_logging(cfg) -> None:
    log_dir = cfg.path("logs")
    log_dir.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(log_dir / "agent.log", encoding="utf-8"), logging.StreamHandler()):
        h.setFormatter(fmt)
        root.addHandler(h)


def run_dirs(cfg) -> list[Path]:
    out = cfg.path("output")
    return sorted(p for p in out.glob("20*") if (p / "deals.json").exists()) if out.exists() else []


def active_run(cfg) -> Path | None:
    """The newest recent run whose workbook has approved = Y rows (so a later rescan never hides your
    approvals); if none has any, the newest run."""
    runs = run_dirs(cfg)
    for run in reversed(runs[-10:]):
        for xlsx in sorted(run.glob("deals_*.xlsx")):
            try:
                if read_approvals(xlsx):
                    return run
            except Exception as exc:  # e.g. the file is open in Excel
                log.warning("could not read approvals from %s: %s", xlsx, exc)
    return runs[-1] if runs else None


def print_summary(result, limit: int = 12) -> None:
    c = result.counts
    print(f"\n{len(result.deals)} deals: {c.get('APPROVABLE', 0)} approvable, {c.get('REVIEW', 0)} need review, "
          f"{c.get('REJECTED', 0)} rejected ({result.hidden_seen} hidden: seen before, same price)")
    if result.skipped_sources:
        print("Skipped sources: " + "; ".join(result.skipped_sources))
    top = [d for d in result.deals if d.status == "APPROVABLE"][:limit]
    if top:
        print(f"\n{'Profit':>8} {'ROI':>5}  {'Buy':>7} {'Sell':>7}  Deal")
        for d in top:
            print(f"{d.profit:>8.2f} {d.roi:>5.0%}  {d.price:>7.2f} {d.sell_price:>7.2f}  {d.title[:48]} ({d.retailer})")
    for label, path in (("Excel", result.xlsx), ("Word ", result.docx)):
        if path:
            print(f"{label}: {path}")


def cmd_scan(cfg, args):
    result = run_scan(cfg, sample=args.sample, dry_run=args.dry_run,
                      only=args.only.split(",") if args.only else None)
    print_summary(result)
    if args.dry_run:
        print("\n(dry run: nothing was saved)")
    return result


def cmd_upload(cfg, args):
    run = Path(args.file).parent if args.file else active_run(cfg)
    if not run:
        sys.exit("No scan output found. Run: python shopping_agent.py scan")
    xlsx = Path(args.file) if args.file else sorted(run.glob("deals_*.xlsx"))[-1]
    approvals = read_approvals(xlsx)
    by_id = {d.deal_id: d for d in load_deals(run / "deals.json")}
    chosen = [(by_id[i], q) for i, q in approvals.items() if i in by_id]
    print(f"Using {run.name}/{xlsx.name}: {len(chosen)} rows marked approved = Y")
    if not chosen:
        print("Open the Excel file, set approved = Y on the deals you want, save, and run this again.")
        return
    client = ShopifyClient(cfg, dry_run=args.dry_run)
    upload_deals(client, cfg, chosen, run, force=args.force)


def cmd_promo(cfg, args):
    run = active_run(cfg)
    if not run:
        sys.exit("No scan output found. Run: python shopping_agent.py scan")
    out = generate_promo(cfg, run, top_n=args.top)
    print(f"Promotion files written to {out}")


def cmd_video(cfg, args):
    run = active_run(cfg)
    if not run:
        sys.exit("No scan output found. Run: python shopping_agent.py scan")
    out = generate_video_plans(cfg, run, render=args.render or cfg.get("video", "render_slideshows", default=False))
    print(f"Video plans written to {out}")


def cmd_daily(cfg, args):
    result = cmd_scan(cfg, args)
    if args.dry_run or not result.out_dir:
        return
    cmd_promo(cfg, argparse.Namespace(top=None))
    cmd_video(cfg, argparse.Namespace(render=False))
    if not args.no_email:
        c = result.counts
        body = (f"{c.get('APPROVABLE', 0)} approvable deals, {c.get('REVIEW', 0)} to review, {c.get('REJECTED', 0)} rejected.\n"
                "Open the Excel file, mark approved = Y, then run: python shopping_agent.py upload")
        send_report(cfg, f"Daily deals: {c.get('APPROVABLE', 0)} approvable", body, [result.xlsx, result.docx])


def cmd_instore(cfg, args):
    path = InStoreSource(cfg).path
    print(f"Created {path}" if write_template(path) else f"{path} already exists")


def cmd_check(cfg, args):
    """Test the Best Buy and Shopify keys so you know the setup works before the first real run."""
    ok_all = True
    print("Best Buy")
    key = cfg.env("BESTBUY_API_KEY")
    if not key:
        print("  [skip] BESTBUY_API_KEY is empty in .env")
    else:
        try:
            data = get_json(f"https://api.bestbuy.com/v1/products(onSale=true)?apiKey={key}&format=json&pageSize=1&show=sku,name,salePrice")
            item = (data.get("products") or [{}])[0]
            print(f"  [ok]   key works. Sample on-sale item: {item.get('name', '?')[:50]} ${item.get('salePrice', '?')}")
        except Exception as exc:
            ok_all = False
            print(f"  [FAIL] {str(exc)[:160]}\n         Key not activated yet? Check the activation email from Best Buy.")
    print("Shopify")
    try:
        client = ShopifyClient(cfg)
        data = client.gql("query { shop { name myshopifyDomain } locations(first: 5) { nodes { name isActive } } "
                          "currentAppInstallation { accessScopes { handle } } }")
        scopes = {s["handle"] for s in data["currentAppInstallation"]["accessScopes"]}
        locs = [n["name"] for n in data["locations"]["nodes"] if n["isActive"]]
        print(f"  [ok]   connected to '{data['shop']['name']}' ({data['shop']['myshopifyDomain']}), API {client.version}")
        print(f"  [ok]   inventory location(s): {', '.join(locs) or 'none found'}")
        need = {"write_products", "write_inventory"}  # a write_ scope also covers reading
        missing = [s for s in sorted(need) if s not in scopes]
        if missing:
            ok_all = False
            print(f"  [FAIL] app is missing access scopes: {', '.join(missing)}. Add them in the Dev Dashboard, release a "
                  "new version, then approve it on the store (see README step 2).")
        else:
            print(f"  [ok]   scopes granted: {', '.join(sorted(scopes))}")
    except Exception as exc:
        ok_all = False
        print(f"  [FAIL] {str(exc)[:300]}")
    print("\nAll good." if ok_all else "\nFix the items marked FAIL, then run:  python shopping_agent.py check")


def main(argv=None):
    p = argparse.ArgumentParser(description="Daily deal-hunting agent", formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog=__doc__)
    p.add_argument("--config", help="path to config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("scan", "daily"):
        s = sub.add_parser(name)
        s.add_argument("--sample", action="store_true", help="use built-in fake data")
        s.add_argument("--dry-run", action="store_true", help="print only; save nothing")
        s.add_argument("--only", help="comma-separated category keys, e.g. dolls,sneakers")
        if name == "daily":
            s.add_argument("--no-email", action="store_true")
    s = sub.add_parser("upload")
    s.add_argument("--file", help="a specific deals_*.xlsx (default: latest scan)")
    s.add_argument("--dry-run", action="store_true", help="show what would be created; call nothing")
    s.add_argument("--force", action="store_true", help="allow REJECTED rows you marked Y (not recommended)")
    s = sub.add_parser("promo")
    s.add_argument("--top", type=int, help="how many top deals to feature (default: approved + top 10)")
    s = sub.add_parser("video")
    s.add_argument("--render", action="store_true", help="also render slideshow videos from photos/<deal_id>/")
    sub.add_parser("instore-template")
    sub.add_parser("check", help="test your Best Buy and Shopify keys")
    args = p.parse_args(argv)

    cfg = load_config(args.config)
    setup_logging(cfg)
    {"scan": cmd_scan, "upload": cmd_upload, "promo": cmd_promo, "video": cmd_video,
     "daily": cmd_daily, "instore-template": cmd_instore, "check": cmd_check}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
