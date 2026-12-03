"""In-store finds you type in (phone-friendly CSV), scored exactly like online deals.
Most retailers publish no clearance API, so this is how store-shelf deals enter the agent."""
from __future__ import annotations

import csv
import logging
from pathlib import Path

from ..categories import classify
from ..models import Deal
from .base import Source, to_float

log = logging.getLogger("agent.sources")
COLUMNS = ["store", "location", "item", "brand", "category", "upc", "shelf_price",
           "clearance_price", "quantity", "size", "color", "image_path", "notes"]


def write_template(path: Path) -> bool:
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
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
