"""
PostgreSQL persistence for SMA 9/20 runs.

Connection string comes from the DATABASE_URL environment variable only
(never hardcode it, never commit it). Tables are created on first use.

  sma920_runs       one row per (run_kind, source, signal_date): re-running the
                    same day replaces that run, so reruns never duplicate data.
  sma920_decisions  one row per ticker per run (every decision, including skips).

`source` keeps data apart: 'SIMULATED' (synthetic bars, never market data),
'ALPACA_DRY_RUN' (real bars, no orders sent) and 'ALPACA_PAPER' (orders sent).
"""
from __future__ import annotations

import os
from typing import Dict, Iterable, Optional

import psycopg

SCHEMA = """
CREATE TABLE IF NOT EXISTS sma920_runs (
    run_id         BIGSERIAL PRIMARY KEY,
    run_kind       TEXT        NOT NULL,
    source         TEXT        NOT NULL,
    signal_date    DATE        NOT NULL,
    run_time       TIMESTAMPTZ NOT NULL DEFAULT now(),
    dry_run        BOOLEAN     NOT NULL,
    watchlist_size INTEGER     NOT NULL,
    evaluated      INTEGER     NOT NULL,
    buys           INTEGER     NOT NULL,
    sells          INTEGER     NOT NULL,
    holds          INTEGER     NOT NULL,
    skips          INTEGER     NOT NULL,
    note           TEXT,
    UNIQUE (run_kind, source, signal_date)
);
CREATE TABLE IF NOT EXISTS sma920_decisions (
    run_id      BIGINT  NOT NULL REFERENCES sma920_runs(run_id) ON DELETE CASCADE,
    ticker      TEXT    NOT NULL,
    action      TEXT    NOT NULL CHECK (action IN ('BUY','SELL','HOLD','SKIP','STOP')),
    reason      TEXT,
    shares      INTEGER,
    close       NUMERIC(14,4),
    sma9        NUMERIC(14,4),
    sma20       NUMERIC(14,4),
    sma9_prev   NUMERIC(14,4),
    sma20_prev  NUMERIC(14,4),
    atr14       NUMERIC(14,4),
    adv20       NUMERIC(20,2),
    stop_price  NUMERIC(14,2),
    order_id    TEXT,
    status      TEXT,
    PRIMARY KEY (run_id, ticker)
);
CREATE INDEX IF NOT EXISTS sma920_decisions_ticker_idx ON sma920_decisions (ticker);
CREATE INDEX IF NOT EXISTS sma920_decisions_action_idx ON sma920_decisions (action) WHERE action <> 'SKIP';
"""

_COLS = ("ticker", "action", "reason", "shares", "close", "sma9", "sma20", "sma9_prev",
         "sma20_prev", "atr14", "adv20", "stop_price", "order_id", "status")


def database_url() -> Optional[str]:
    return os.environ.get("DATABASE_URL") or None


def connect(url: Optional[str] = None):
    url = url or database_url()
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg.connect(url, connect_timeout=15)


def save_run(conn, *, run_kind: str, source: str, signal_date: str, dry_run: bool,
             watchlist_size: int, rows: Iterable[Dict], note: str = "") -> int:
    """Replace the run for (run_kind, source, signal_date) with these decision rows. Returns run_id."""
    rows = list(rows)
    counts = {a: sum(1 for r in rows if r["action"] == a) for a in ("BUY", "SELL", "HOLD", "SKIP")}
    with conn.transaction():
        conn.execute(SCHEMA)
        conn.execute("DELETE FROM sma920_runs WHERE run_kind=%s AND source=%s AND signal_date=%s",
                     (run_kind, source, signal_date))
        run_id = conn.execute(
            """INSERT INTO sma920_runs (run_kind, source, signal_date, dry_run, watchlist_size,
                                        evaluated, buys, sells, holds, skips, note)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING run_id""",
            (run_kind, source, signal_date, dry_run, watchlist_size, len(rows),
             counts["BUY"], counts["SELL"], counts["HOLD"], counts["SKIP"], note or None),
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO sma920_decisions (run_id, {', '.join(_COLS)}) "
                f"VALUES (%s, {', '.join(['%s'] * len(_COLS))})",
                [(run_id, *[r.get(c) for c in _COLS]) for r in rows],
            )
    return run_id
