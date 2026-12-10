"""
Backup daily bars from massive.com, used only when Alpaca cannot supply them.

READ ONLY. One "grouped daily" request returns every US stock for one date, so
30 sessions of history cost 30 requests. Bars are split-adjusted, like Alpaca's.
"""
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://api.massive.com"
SOURCE = "massive.com"
KEY_NAMES = ("MASSIVE_API_KEY", "POLYGON_API_KEY")


def api_key():
    return next((os.environ[n] for n in KEY_NAMES if os.environ.get(n)), "")


def _get(path):
    req = urllib.request.Request(BASE + path, headers={"Authorization": "Bearer " + api_key()})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as exc:
            if (exc.code != 429 and exc.code < 500) or attempt == 3:
                raise
        except urllib.error.URLError:
            if attempt == 3:
                raise
        time.sleep(15 * (attempt + 1))


def fetch(symbols, session_dates):
    """{symbol: [(date, open, high, low, close, volume), ...]} oldest first."""
    if not api_key():
        raise RuntimeError("no Massive API key set (MASSIVE_API_KEY or POLYGON_API_KEY)")
    wanted = set(symbols)
    out = {}
    for d in sorted(session_dates):
        payload = _get(f"/v2/aggs/grouped/locale/us/market/stocks/{d.isoformat()}?adjusted=true")
        for b in payload.get("results") or []:
            if b["T"] in wanted:
                out.setdefault(b["T"], []).append(
                    (d, float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"]), float(b["v"])))
    return out


def fetch_range(symbol, start, end):
    """Long history for one symbol: [(date, open, high, low, close, volume), ...] oldest first."""
    if not api_key():
        raise RuntimeError("no Massive API key set (MASSIVE_API_KEY or POLYGON_API_KEY)")
    payload = _get(f"/v2/aggs/ticker/{symbol}/range/1/day/{start.isoformat()}/{end.isoformat()}"
                   "?adjusted=true&sort=asc&limit=5000")
    # A daily bar's timestamp is midnight New York time, so the UTC date is the session date.
    return [(datetime.fromtimestamp(b["t"] / 1000, timezone.utc).date(), float(b["o"]), float(b["h"]),
             float(b["l"]), float(b["c"]), float(b["v"])) for b in payload.get("results") or []]


def earnings(symbols, today):
    """Next earnings date per symbol: {symbol: {"date", "time", "status"}}. Information only."""
    if not api_key():
        raise RuntimeError("no Massive API key set (MASSIVE_API_KEY or POLYGON_API_KEY)")
    end = today + timedelta(days=200)
    payload = _get(f"/benzinga/v1/earnings?ticker.any_of={','.join(symbols)}&date.gte={today.isoformat()}"
                   f"&date.lte={end.isoformat()}&sort=date.asc&limit=50000")
    out = {}
    for e in payload.get("results") or []:
        if e.get("ticker") and e.get("date"):
            out.setdefault(e["ticker"], {"date": e["date"], "time": e.get("time"),
                                         "status": e.get("date_status")})
    return out
