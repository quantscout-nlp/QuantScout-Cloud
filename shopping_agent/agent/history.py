"""SQLite memory of deals already seen, so repeat runs surface only what is new or cheaper."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .models import Deal, now_iso


class History:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute("""CREATE TABLE IF NOT EXISTS seen (
            deal_id TEXT PRIMARY KEY, title TEXT, retailer TEXT, first_seen TEXT, last_seen TEXT,
            last_price REAL, lowest_price REAL)""")

    def annotate(self, deals: list[Deal]) -> None:
        for d in deals:
            row = self.db.execute("SELECT last_price FROM seen WHERE deal_id=?", (d.deal_id,)).fetchone()
            d.seen_before = row is not None
            d.prev_price = row[0] if row else None

    def record(self, deals: list[Deal]) -> None:
        stamp = now_iso()
        for d in deals:
            self.db.execute("""INSERT INTO seen VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(deal_id) DO UPDATE SET last_seen=excluded.last_seen, last_price=excluded.last_price,
                lowest_price=MIN(lowest_price, excluded.last_price)""",
                            (d.deal_id, d.title, d.retailer, stamp, stamp, d.price, d.price))
        self.db.commit()

    def close(self):
        self.db.close()
