"""The Deal record that flows through scan -> report -> upload -> promo."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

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
