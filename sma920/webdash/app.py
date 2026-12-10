"""
SMA9/SMA20 Crossover Trading Dashboard.

READ ONLY: this program only sends GET requests. It never places, changes or
cancels an order.

  python app.py              serve the dashboard on $PORT (default 8920)
  python app.py --report     print a short text report of today's triggers
  python app.py --snapshot   write snapshot.json (shown when no keys are set)

Keys: ALPACA_PAPER_API_KEY and ALPACA_PAPER_SECRET_KEY (data only).
"""
import json
import math
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import massive_bars  # noqa: E402

HERE = Path(__file__).resolve().parent
ET = ZoneInfo("America/New_York")
TRADING = "https://paper-api.alpaca.markets"
DATA = "https://data.alpaca.markets"
PROJECT_FOLDER = os.environ.get(
    "PROJECT_FOLDER",
    r"F:\Moving Average SMA9 & SMA20 Crossover Strategy & Bot Part 2, Dec 3, 2026")
REFRESH_SECONDS = 60
MIN_PRICE = 5.0
MIN_AVG_DOLLAR_VOLUME = 10_000_000
VIEW_ONLY = ["MTD", "SNDK"]   # searchable on the dashboard; the bot does not trade them


def load_watchlist():
    text = (HERE / "universal_watchlist.txt").read_text(encoding="utf-8")
    out = set()
    for line in text.splitlines():
        for token in line.split("#", 1)[0].replace(",", " ").split():
            out.add(token.strip().upper())
    return sorted(out)


def load_keys():
    key = os.environ.get("ALPACA_PAPER_API_KEY", "")
    secret = os.environ.get("ALPACA_PAPER_SECRET_KEY", "")
    env_file = HERE.parent / ".env"          # local runs only; never deployed
    if (not key or not secret) and env_file.exists():
        values = {}
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                values[name.strip()] = value.strip().strip('"').strip("'")
        key = values.get("ALPACA_PAPER_API_KEY", "")
        secret = values.get("ALPACA_PAPER_SECRET_KEY", "")
    return key, secret


def api_get(base, path, params=None):
    key, secret = load_keys()
    url = base + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(
        url, headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as exc:
            if exc.code != 429 and exc.code < 500:
                raise
            if attempt == 2:
                raise
        except urllib.error.URLError:
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)


def calendar(now):
    return api_get(TRADING, "/v2/calendar", {
        "start": (now.date() - timedelta(days=14)).isoformat(),
        "end": (now.date() + timedelta(days=20)).isoformat()})


def last_completed_session(cal, now):
    """Most recent session whose daily bar is final (close + 15 minutes)."""
    for day in reversed(cal):
        close = datetime.combine(date.fromisoformat(day["date"]),
                                 dtime.fromisoformat(day["close"]), ET)
        if now >= close + timedelta(minutes=15):
            return date.fromisoformat(day["date"])
    raise RuntimeError("no completed trading session found")


def fetch_bars(symbols, start, last_date):
    end = datetime.now(timezone.utc) - timedelta(minutes=16)
    rows = {}
    for i in range(0, len(symbols), 100):
        params = {"symbols": ",".join(symbols[i:i + 100]), "timeframe": "1Day",
                  "start": start.isoformat(), "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "adjustment": "split", "feed": "sip", "limit": 10000}
        while True:
            payload = api_get(DATA, "/v2/stocks/bars", params)
            for sym, bars in (payload.get("bars") or {}).items():
                for b in bars:
                    d = datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(ET).date()
                    if d <= last_date:
                        rows.setdefault(sym, {})[d] = (float(b["c"]), float(b["v"]))
            if not payload.get("next_page_token"):
                break
            params["page_token"] = payload["next_page_token"]
    return {s: [(d, *v) for d, v in sorted(r.items())] for s, r in rows.items()}


def fetch_prices(symbols):
    """Latest trade per symbol. Real-time SIP if the plan allows it, else 15-min delayed."""
    last_error = None
    for feed, label in (("sip", "real-time (SIP)"), ("delayed_sip", "15-min delayed (SIP)")):
        try:
            out = {}
            for i in range(0, len(symbols), 100):
                payload = api_get(DATA, "/v2/stocks/snapshots",
                                  {"symbols": ",".join(symbols[i:i + 100]), "feed": feed})
                for sym, snap in payload.items():
                    trade = (snap or {}).get("latestTrade")
                    if trade:
                        out[sym] = (float(trade["p"]), trade["t"])
            return out, label
        except urllib.error.HTTPError as exc:
            last_error = exc
    raise last_error


def sma(values, length, offset=0):
    end = len(values) - offset
    if end < length:
        return None
    return math.fsum(values[end - length:end]) / length


def classify(price, s9, s20, p9, p20):
    """The dashboard's trigger rules. The cross uses completed daily bars; price is current."""
    cross_up = p9 <= p20 and s9 > s20
    cross_down = p9 >= p20 and s9 < s20
    if cross_up:
        return ("BUY" if price > s9 else "CROSS UP - WAIT")
    if cross_down:
        return ("SELL" if price < s9 else "CROSS DOWN - WAIT")
    return "UPTREND" if s9 > s20 else "DOWNTREND"


def make_row(symbol, bars, current):
    closes = [b[1] for b in bars]
    s9, s20, s50 = sma(closes, 9), sma(closes, 20), sma(closes, 50)
    p9, p20 = sma(closes, 9, 1), sma(closes, 20, 1)
    close = closes[-1]
    price, price_time = current if current else (close, None)
    adv20 = math.fsum(b[1] * b[2] for b in bars[-20:]) / 20
    signal = classify(price, s9, s20, p9, p20)
    bot_buy = (p9 <= p20 and s9 > s20 and close > s9 and close >= MIN_PRICE
               and adv20 >= MIN_AVG_DOLLAR_VOLUME)
    return {"ticker": symbol, "signal": signal, "price": price, "price_time": price_time,
            "close": close, "change": price - close, "change_pct": (price / close - 1) * 100,
            "sma9": s9, "sma20": s20, "sma50": s50, "sma9_prev": p9, "sma20_prev": p20,
            "above_sma50": None if s50 is None else price > s50,
            "adv20": adv20, "bot_buy": bot_buy}


def regime(bars, current):
    closes = [b[1] for b in bars]
    price = current[0] if current else closes[-1]
    s50, s200 = sma(closes, 50), sma(closes, 200)
    if price > s50 > s200:
        label = "BULL"
    elif price < s200:
        label = "BEAR"
    else:
        label = "MIXED"
    # SMA9 and SMA20 are shown for comparison only; the label uses price, SMA50 and SMA200.
    return {"label": label, "symbol": "SPY", "price": price, "sma9": sma(closes, 9),
            "sma20": sma(closes, 20), "sma50": s50, "sma200": s200}


def bars_with_fallback(watch, t):
    """Alpaca SIP first; massive.com for any ticker without a bar for session t.
    Returns (bars, set of tickers served by massive.com, SPY bars, SPY source)."""
    start = t - timedelta(days=130)
    try:
        bars = fetch_bars(watch, start, t)
    except OSError as exc:
        print(f"Alpaca daily bars failed: {exc}", file=sys.stderr, flush=True)
        bars = {}
    backup = set()
    need = [s for s in watch if not bars.get(s) or bars[s][-1][0] != t]
    if need and massive_bars.api_key():
        try:
            cal = api_get(TRADING, "/v2/calendar", {"start": start.isoformat(), "end": t.isoformat()})
            sessions = [date.fromisoformat(d["date"]) for d in cal]
            for sym, rows in massive_bars.fetch(need, sessions).items():
                if rows[-1][0] == t:
                    bars[sym] = [(r[0], r[4], r[5]) for r in rows]
                    backup.add(sym)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"massive.com backup failed: {exc}", file=sys.stderr, flush=True)

    spy_start = t - timedelta(days=330)
    try:
        spy = fetch_bars(["SPY"], spy_start, t).get("SPY")
    except OSError:
        spy = None
    spy_source = "Alpaca SIP"
    if not spy or spy[-1][0] != t:
        spy = [(r[0], r[4], r[5]) for r in massive_bars.fetch_range("SPY", spy_start, t)]
        spy_source = massive_bars.SOURCE
    return bars, backup, spy, spy_source


def fetch_news(symbols):
    """Headlines from the last 24 hours, newest first. Display only: never changes a signal."""
    wanted = set(symbols)
    params = {"symbols": ",".join(symbols), "limit": 50, "sort": "desc",
              "start": (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    out = {}
    for _ in range(8):
        payload = api_get(DATA, "/v1beta1/news", params)
        for item in payload.get("news") or []:
            for sym in item.get("symbols") or []:
                if sym in wanted:
                    entry = out.setdefault(sym, {"count": 0, "headline": item.get("headline", ""),
                                                 "url": item.get("url", ""), "at": item.get("created_at")})
                    entry["count"] += 1
        if not payload.get("next_page_token"):
            break
        params["page_token"] = payload["next_page_token"]
    return out


_bars_cache = {}
_news_cache = {"at": 0.0, "news": None}
_earnings_cache = {"at": 0.0, "dates": None}


def build():
    now = datetime.now(ET)
    cal = calendar(now)
    t = last_completed_session(cal, now)
    watch = load_watchlist()
    extra = [s for s in VIEW_ONLY if s not in watch]
    symbols = watch + extra
    # Bars are refetched once per session; if the backup was needed, Alpaca is retried every 15 min.
    stale_backup = _bars_cache.get("used_backup") and time.time() - _bars_cache["at"] > 900
    if _bars_cache.get("date") != t or stale_backup:
        bars, backup, spy, spy_source = bars_with_fallback(symbols, t)
        _bars_cache.update(date=t, bars=bars, backup=backup, spy=spy, spy_source=spy_source,
                           used_backup=bool(backup) or spy_source == massive_bars.SOURCE,
                           at=time.time(), fetched_at=now.isoformat(timespec="seconds"))
    bars, spy, backup = _bars_cache["bars"], _bars_cache["spy"], _bars_cache["backup"]
    prices, feed = fetch_prices(symbols + ["SPY"])
    if time.time() - _earnings_cache["at"] > 6 * 3600:
        try:
            _earnings_cache["dates"] = massive_bars.earnings(symbols, now.date())
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"Earnings fetch failed: {exc}", file=sys.stderr, flush=True)
            _earnings_cache["dates"] = None
        _earnings_cache["at"] = time.time()
    earnings = _earnings_cache["dates"]
    if time.time() - _news_cache["at"] > 600:
        try:
            _news_cache["news"] = fetch_news(symbols)
        except (OSError, ValueError) as exc:
            print(f"News fetch failed: {exc}", file=sys.stderr, flush=True)
            _news_cache["news"] = None
        _news_cache["at"] = time.time()
    news = _news_cache["news"]

    rows, view_only, skipped = [], [], []
    for s in symbols:
        b = bars.get(s)
        if not b or len(b) < 21 or b[-1][0] != t:
            if s in watch:
                skipped.append(s)
            continue
        row = make_row(s, b, prices.get(s))
        row["bar_source"] = massive_bars.SOURCE if s in backup else "Alpaca SIP"
        row["news"] = (news or {}).get(s)
        row["earnings"] = (earnings or {}).get(s)
        if s in watch:
            rows.append(row)
        else:
            view_only.append(dict(row, view_only=True, bot_buy=False))

    with50 = [r for r in rows if r["above_sma50"] is not None]
    reg = regime(spy, prices.get("SPY"))
    reg["breadth_above_sma50_pct"] = (
        100 * sum(r["above_sma50"] for r in with50) / len(with50) if with50 else None)
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "live": True,
        "price_feed": feed,
        "signal_date": t.isoformat(),
        "bars": {"date": t.isoformat(), "fetched_at": _bars_cache["fetched_at"],
                 "from_alpaca": sum(r["bar_source"] == "Alpaca SIP" for r in rows),
                 "from_massive": sum(r["bar_source"] == massive_bars.SOURCE for r in rows),
                 "spy_source": _bars_cache["spy_source"]},
        "news_available": news is not None,
        "sessions": [{"date": d["date"], "open": d["open"], "close": d["close"]}
                     for d in cal if d["date"] >= now.date().isoformat()],
        "regime": reg,
        "watchlist_size": len(watch),
        "skipped": skipped,
        "rows": rows,
        "view_only_rows": view_only,
        "earnings_available": earnings is not None,
        "project_folder": PROJECT_FOLDER,
    }


_cache = {"at": 0.0, "data": None, "error": None}
_lock = threading.Lock()


def current_data():
    key, secret = load_keys()
    if not (key and secret):
        snap = HERE / "snapshot.json"
        if snap.exists():
            data = json.loads(snap.read_text(encoding="utf-8"))
            data.update(live=False, error="No data keys set on this server, so this is a saved snapshot.")
            return data
        return {"live": False, "error": "No data keys set and no snapshot available.", "rows": []}
    with _lock:
        if time.time() - _cache["at"] >= REFRESH_SECONDS:
            try:
                _cache.update(data=build(), error=None)
            except Exception as exc:                      # keep serving the last good data
                _cache["error"] = f"Refresh failed: {type(exc).__name__} {getattr(exc, 'code', '')}".strip()
                print(_cache["error"], file=sys.stderr, flush=True)
            _cache["at"] = time.time()
        if _cache["data"] is None:
            return {"live": False, "error": _cache["error"], "rows": []}
        return dict(_cache["data"], error=_cache["error"])


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self.reply(200, "text/html; charset=utf-8", (HERE / "index.html").read_bytes())
        elif path == "/api/data":
            self.reply(200, "application/json", json.dumps(current_data()).encode())
        elif path == "/health":
            self.reply(200, "text/plain", b"ok")
        else:
            self.reply(404, "text/plain", b"not found")

    def reply(self, code, content_type, body):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def report(data):
    r = data["regime"]
    print(f"SMA9/SMA20 report | built {data['generated_at']} | daily bars through {data['signal_date']}"
          f" | prices {data['price_feed']}")
    print(f"Regime: {r['label']} (SPY {r['price']:.2f}, SMA50 {r['sma50']:.2f}, SMA200 {r['sma200']:.2f};"
          f" {r['breadth_above_sma50_pct']:.0f}% of watchlist above SMA50)")
    print(f"Evaluated {len(data['rows'])} of {data['watchlist_size']} tickers")
    b = data["bars"]
    print(f"Daily bars {b['date']}: Alpaca SIP {b['from_alpaca']}, massive.com {b['from_massive']}"
          f" (fetched {b['fetched_at']})")
    for sig in ("BUY", "SELL", "CROSS UP - WAIT", "CROSS DOWN - WAIT"):
        hits = [x for x in data["rows"] if x["signal"] == sig]
        print(f"\n{sig}: {len(hits)}")
        for x in sorted(hits, key=lambda x: -x["adv20"]):
            print(f"  {x['ticker']:<6} price {x['price']:.2f}  SMA9 {x['sma9']:.2f}"
                  f"  SMA20 {x['sma20']:.2f}  SMA50 {x['sma50'] or float('nan'):.2f}")


def main():
    if "--report" in sys.argv:
        report(build())
    elif "--snapshot" in sys.argv:
        (HERE / "snapshot.json").write_text(json.dumps(build()), encoding="utf-8")
        print("snapshot.json written")
    else:
        port = int(os.environ.get("PORT", "8920"))
        print(f"Dashboard on port {port}", flush=True)
        ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
