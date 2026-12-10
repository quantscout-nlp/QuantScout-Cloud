"""
SMA 9 / SMA 20 crossover bot for Alpaca PAPER trading (PHASE 2).

A thin wrapper: it fetches data, calls sma920_engine.decide(), and sends the
resulting orders to Alpaca. It contains NO strategy logic of its own.

Runs:
  python sma920_bot.py signal   -> Run A, schedule daily at 8:00 PM US/Eastern
  python sma920_bot.py stop     -> Run B, schedule daily at 9:35 AM US/Eastern

DRY_RUN = True logs every decision to sma920_journal.csv but submits,
cancels and changes nothing at Alpaca.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd
import requests

import sma920_engine as engine
from webdash import massive_bars

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
DRY_RUN = True

# Hardcoded to Alpaca's PAPER endpoint; this bot can never place a live order.
PAPER_BASE = "https://paper-api.alpaca.markets"
DATA_BASE = "https://data.alpaca.markets"
DATA_FEED = "sip"            # consolidated feed; free plans may read it 15+ min delayed
DATA_DELAY_MINUTES = 16      # request bars only up to now - 16 min (free-plan SIP rule)
BAR_ADJUSTMENT = "split"     # split-adjusted only
BARS_TO_FETCH = 30
LOOKBACK_CALENDAR_DAYS = 70  # calendar days requested to guarantee 30 daily bars
BAR_FINAL_MINUTES = 15       # a session's daily bar is treated as final 15 min after the close
FILL_LOOKBACK_DAYS = 5       # Run B: look this far back for opg BUYs (submitted the prior evening)
HTTP_TIMEOUT = 20
HTTP_RETRIES = 3
CANCEL_WAIT_SECONDS = 15

ET = ZoneInfo("America/New_York")
HERE = Path(__file__).resolve().parent
JOURNAL_PATH = HERE / "sma920_journal.csv"
JOURNAL_FIELDS = [
    "run", "run_time", "signal_date", "ticker", "action", "reason",
    "close", "sma9", "sma20", "sma9_prev", "sma20_prev", "atr14", "adv20",
    "shares", "stop_price", "order_id", "status", "bar_source", "bar_fetched_at",
]
ALPACA_SOURCE = "alpaca-sip"

# Paper-key names are checked first so the live keys in the same .env are never picked.
KEY_NAMES = ("ALPACA_PAPER_API_KEY", "ALPACA_PAPER_KEY", "ALPACA_PAPER_KEY_ID",
             "APCA_API_KEY_ID", "ALPACA_API_KEY", "ALPACA_KEY_ID", "ALPACA_ID")
SECRET_NAMES = ("ALPACA_PAPER_SECRET_KEY", "ALPACA_PAPER_SECRET", "ALPACA_PAPER_API_SECRET",
                "APCA_API_SECRET_KEY", "ALPACA_SECRET_KEY", "ALPACA_API_SECRET", "ALPACA_SECRET")

ORDER_PREFIX = engine.ORDER_PREFIX + "-"
ROUTINE_SKIPS = {"no bullish cross on T", "Close(T) <= SMA9(T)", "Close(T) < min price",
                 "20-day avg dollar volume below floor"}


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------
def load_credentials():
    try:
        from dotenv import load_dotenv
        for path in (Path.cwd() / ".env", HERE / ".env", HERE.parent / ".env"):
            if path.exists():
                load_dotenv(path, override=False)
    except ImportError:
        pass
    key = next((os.environ[n] for n in KEY_NAMES if os.environ.get(n)), "")
    secret = next((os.environ[n] for n in SECRET_NAMES if os.environ.get(n)), "")
    if not key or not secret:
        sys.exit("Missing Alpaca PAPER credentials. Add ALPACA_PAPER_API_KEY and "
                 "ALPACA_PAPER_SECRET_KEY to your .env file.")
    return key, secret


# ---------------------------------------------------------------------------
# Alpaca REST client
# ---------------------------------------------------------------------------
class AlpacaError(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(f"HTTP {status}: {text[:300]}")
        self.status = status
        self.text = text


class Alpaca:
    def __init__(self, key: str, secret: str):
        self.session = requests.Session()
        self.session.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})

    def request(self, method: str, url: str, **kwargs):
        last_error = ""
        for attempt in range(HTTP_RETRIES):
            try:
                r = self.session.request(method, url, timeout=HTTP_TIMEOUT, **kwargs)
            except requests.RequestException as exc:
                last_error = str(exc)
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                last_error = f"HTTP {r.status_code}: {r.text[:200]}"
                time.sleep(2 ** attempt)
                continue
            if r.status_code >= 400:
                raise AlpacaError(r.status_code, r.text)
            return r.json() if r.content else None
        raise AlpacaError(0, f"request failed after {HTTP_RETRIES} attempts: {last_error}")

    def get(self, path: str, params: Optional[Dict] = None, base: str = PAPER_BASE):
        return self.request("GET", base + path, params=params)

    def post(self, path: str, body: Dict):
        return self.request("POST", PAPER_BASE + path, json=body)

    def delete(self, path: str):
        return self.request("DELETE", PAPER_BASE + path)

    # --- convenience ---
    def account(self) -> Dict:
        return self.get("/v2/account")

    def positions(self) -> Dict[str, str]:
        return {p["symbol"]: p["qty"] for p in self.get("/v2/positions")}

    def position_qty(self, symbol: str) -> Optional[str]:
        try:
            return self.get(f"/v2/positions/{symbol}")["qty"]
        except AlpacaError as exc:
            if exc.status == 404:
                return None
            raise

    def orders(self, **params) -> List[Dict]:
        return self.get("/v2/orders", params=params) or []


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def last_completed_session(api: Alpaca, now_et: datetime) -> date:
    """Most recent trading session whose daily bar is final."""
    start = (now_et.date() - timedelta(days=14)).isoformat()
    calendar = api.get("/v2/calendar", params={"start": start, "end": now_et.date().isoformat()})
    for day in reversed(calendar):
        session = date.fromisoformat(day["date"])
        close = datetime.combine(session, dtime.fromisoformat(day["close"]), ET)
        if now_et >= close + timedelta(minutes=BAR_FINAL_MINUTES):
            return session
    raise RuntimeError("no completed trading session found in the last 14 days")


def fetch_daily_bars(api: Alpaca, symbols: List[str], start: date, last_date: date) -> Dict[str, pd.DataFrame]:
    """Split-adjusted completed daily bars dated <= last_date, oldest first, last BARS_TO_FETCH rows."""
    end_utc = datetime.now(timezone.utc) - timedelta(minutes=DATA_DELAY_MINUTES)
    rows: Dict[str, list] = {}
    for i in range(0, len(symbols), 100):
        params = {
            "symbols": ",".join(symbols[i:i + 100]),
            "timeframe": "1Day",
            "start": start.isoformat(),
            "end": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "adjustment": BAR_ADJUSTMENT,
            "feed": DATA_FEED,
            "limit": 10000,
        }
        while True:
            payload = api.get("/v2/stocks/bars", params=params, base=DATA_BASE)
            for sym, bars in (payload.get("bars") or {}).items():
                for b in bars:
                    d = pd.Timestamp(b["t"]).tz_convert(ET).date()
                    if d <= last_date:
                        rows.setdefault(sym, []).append((d, b["o"], b["h"], b["l"], b["c"], b["v"]))
            token = payload.get("next_page_token")
            if not token:
                break
            params["page_token"] = token
    out = {}
    for sym, r in rows.items():
        df = pd.DataFrame(sorted(r), columns=["date", "open", "high", "low", "close", "volume"])
        df = df.drop_duplicates("date", keep="last").set_index("date")
        out[sym] = df.iloc[-BARS_TO_FETCH:]
    return out


def fetch_bars_with_fallback(api: Alpaca, symbols: List[str], last_date: date):
    """Alpaca SIP first. Any ticker without a bar for last_date is refetched from massive.com.
    A ticker's history always comes from one provider, never a mix.
    Returns (bars, {ticker: source}, fetched_at)."""
    start = last_date - timedelta(days=LOOKBACK_CALENDAR_DAYS)
    failure = None
    try:
        bars = fetch_daily_bars(api, symbols, start, last_date)
    except AlpacaError as exc:
        bars, failure = {}, exc
        print(f"WARNING: Alpaca daily bars failed ({exc}); trying {massive_bars.SOURCE}")

    source = {s: ALPACA_SOURCE for s in bars}
    need = [s for s in symbols
            if s not in bars or bars[s].empty or bars[s].index[-1] != last_date]
    if need:
        try:
            calendar = api.get("/v2/calendar",
                               params={"start": start.isoformat(), "end": last_date.isoformat()})
            sessions = [date.fromisoformat(d["date"]) for d in calendar][-BARS_TO_FETCH:]
            for sym, rows in massive_bars.fetch(need, sessions).items():
                if rows and rows[-1][0] == last_date:
                    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
                    bars[sym] = df.set_index("date")
                    source[sym] = massive_bars.SOURCE
        except (AlpacaError, OSError, RuntimeError, ValueError) as exc:
            print(f"WARNING: {massive_bars.SOURCE} backup failed ({exc})")

    if failure is not None and not bars:
        raise failure
    return bars, source, datetime.now(ET).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------
def submit(api: Alpaca, body: Dict) -> str:
    if DRY_RUN:
        return "DRY_RUN: not submitted"
    try:
        order = api.post("/v2/orders", body)
        return f"submitted (alpaca id {order['id']})"
    except AlpacaError as exc:
        if exc.status == 422 and "client_order_id" in exc.text:
            return "already submitted (duplicate client_order_id)"
        return f"ERROR {exc}"


def open_sma920_stops(api: Alpaca, symbol: str) -> List[Dict]:
    return [o for o in api.orders(status="open", symbols=symbol, limit=500)
            if o["side"] == "sell" and o["type"] in ("stop", "stop_limit")
            and (o.get("client_order_id") or "").startswith(ORDER_PREFIX)]


def owned_by_sma920(api: Alpaca, symbol: str) -> bool:
    """True if the most recent filled BUY for this symbol was an SMA920 order."""
    for o in api.orders(status="closed", symbols=symbol, limit=500, direction="desc"):
        if o["side"] == "buy" and float(o.get("filled_qty") or 0) > 0:
            return (o.get("client_order_id") or "").startswith(ORDER_PREFIX)
    return False


def cancel_sma920_stops(api: Alpaca, symbol: str):
    """Cancel this symbol's SMA920 stop orders and wait until they are final.
    Returns (note, canceled_orders) so a failed exit can restore protection."""
    stops = open_sma920_stops(api, symbol)
    if DRY_RUN:
        return f"DRY_RUN: would cancel {len(stops)} stop order(s)", []
    for o in stops:
        try:
            api.delete(f"/v2/orders/{o['id']}")
        except AlpacaError as exc:
            if exc.status not in (404, 422):
                raise
        deadline = time.time() + CANCEL_WAIT_SECONDS
        while time.time() < deadline:
            status = api.get(f"/v2/orders/{o['id']}")["status"]
            if status in ("canceled", "filled", "expired", "rejected"):
                break
            time.sleep(1)
        else:
            raise RuntimeError(f"stop order {o['id']} for {symbol} did not cancel in time")
    return f"canceled {len(stops)} stop order(s)", stops


def fmt_qty(qty: float) -> str:
    return str(int(qty)) if float(qty).is_integer() else str(qty)


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------
def journal(row: Dict) -> None:
    if JOURNAL_PATH.exists():
        with JOURNAL_PATH.open(encoding="utf-8") as f:
            header = f.readline().strip()
        if header != ",".join(JOURNAL_FIELDS):   # columns changed: keep the old file aside
            JOURNAL_PATH.rename(JOURNAL_PATH.with_name(f"{JOURNAL_PATH.stem}.{int(time.time())}.old.csv"))
    new_file = not JOURNAL_PATH.exists()
    out = {k: row.get(k, "") for k in JOURNAL_FIELDS}
    for k in ("close", "sma9", "sma20", "sma9_prev", "sma20_prev", "atr14", "adv20"):
        if isinstance(out[k], float):
            out[k] = f"{out[k]:.4f}"
    with JOURNAL_PATH.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=JOURNAL_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerow(out)
    print(f"{out['ticker']:<6} {out['action']:<5} {out['reason']}"
          + (f" | {out['status']}" if out["status"] else ""))


# ---------------------------------------------------------------------------
# Run A - signal run (8:00 PM ET)
# ---------------------------------------------------------------------------
def run_signal(api: Alpaca) -> None:
    now = datetime.now(ET)
    run_time = now.isoformat(timespec="seconds")
    t_date = last_completed_session(api, now)
    t_str = t_date.isoformat()
    print(f"Signal run | T = {t_str} | DRY_RUN = {DRY_RUN}")

    bars, source, fetched_at = fetch_bars_with_fallback(api, engine.WATCHLIST, t_date)
    backup = sorted(t for t, s in source.items() if s == massive_bars.SOURCE)
    print(f"Daily bars {t_str} | Alpaca SIP: {len(source) - len(backup)} | "
          f"{massive_bars.SOURCE}: {len(backup)} | fetched {fetched_at}"
          + (f" | from backup: {', '.join(backup)}" if backup else ""))
    usable = {}
    for ticker in engine.WATCHLIST:
        df = bars.get(ticker)
        if df is None or df.empty:
            journal({"run": "signal", "run_time": run_time, "signal_date": t_str, "ticker": ticker,
                     "action": engine.SKIP, "reason": "no data from Alpaca or massive.com"})
        elif df.index[-1] != t_date:
            journal({"run": "signal", "run_time": run_time, "signal_date": t_str, "ticker": ticker,
                     "action": engine.SKIP, "reason": f"stale data (last bar {df.index[-1]})"})
        else:
            usable[ticker] = df

    positions = api.positions()
    held = set(positions) & set(engine.WATCHLIST)   # held by ANY strategy blocks a BUY
    buying_power = float(api.account()["buying_power"])

    routine_skips = 0
    owned = {t for t in held if owned_by_sma920(api, t)}   # only these may be sold by us
    for d in engine.decide(usable, held, buying_power, exit_eligible=owned):
        if d["action"] == engine.SKIP and d["reason"] in ROUTINE_SKIPS:
            routine_skips += 1   # counted, not journaled: ~thousands of rows a day otherwise
            continue
        ticker = d["ticker"]
        row = dict(d, run="signal", run_time=run_time, signal_date=d["signal_date"] or t_str,
                   bar_source=source.get(ticker, ""), bar_fetched_at=fetched_at)

        if d["action"] == engine.SELL:
            cid = engine.client_order_id(ticker, row["signal_date"], engine.SELL)
            cancel_note, canceled = cancel_sma920_stops(api, ticker)
            qty = positions[ticker] if DRY_RUN else api.position_qty(ticker)
            if qty is None:
                row.update(action=engine.SKIP, reason="position already closed (stop filled)",
                           status=cancel_note)
                journal(row)
                continue
            status = submit(api, {"symbol": ticker, "qty": fmt_qty(float(qty)), "side": "sell",
                                  "type": "market", "time_in_force": "opg", "client_order_id": cid})
            if status.startswith("ERROR") and canceled:
                # The exit failed after its stop was canceled: put the same stop back.
                old = canceled[0]
                restored = submit(api, {"symbol": ticker, "qty": old["qty"], "side": "sell",
                                        "type": "stop", "stop_price": old["stop_price"],
                                        "time_in_force": "gtc",
                                        "client_order_id": engine.client_order_id(
                                            ticker, row["signal_date"], "STOPR")})
                status += f"; STOP RESTORED at {old['stop_price']}: {restored}"
            row.update(shares=fmt_qty(float(qty)), order_id=cid, status=f"{cancel_note}; {status}")

        elif d["action"] == engine.BUY:
            cid = engine.client_order_id(ticker, row["signal_date"], engine.BUY)
            status = submit(api, {"symbol": ticker, "qty": str(d["shares"]), "side": "buy",
                                  "type": "market", "time_in_force": "opg", "client_order_id": cid})
            row.update(order_id=cid, status=status)

        journal(row)

    print(f"Evaluated {len(usable)} of {len(engine.WATCHLIST)} tickers; "
          f"{routine_skips} had no signal (not journaled).")


# ---------------------------------------------------------------------------
# Run B - stop run (9:35 AM ET)
# ---------------------------------------------------------------------------
def run_stop(api: Alpaca) -> None:
    now = datetime.now(ET)
    run_time = now.isoformat(timespec="seconds")
    today = now.date()
    print(f"Stop run | {today} | DRY_RUN = {DRY_RUN}")

    after = (now - timedelta(days=FILL_LOOKBACK_DAYS)).isoformat(timespec="seconds")
    orders = api.orders(status="closed", after=after, limit=500, direction="asc")
    positions = api.positions()
    found = 0

    for o in orders:
        parsed = engine.parse_client_order_id(o.get("client_order_id") or "")
        if not parsed or parsed[2] != engine.BUY:
            continue
        filled_qty = float(o.get("filled_qty") or 0)
        if filled_qty <= 0 or not o.get("filled_at"):
            continue
        if pd.Timestamp(o["filled_at"]).tz_convert(ET).date() != today:
            continue
        found += 1
        ticker, signal_date, _ = parsed
        cid = engine.client_order_id(ticker, signal_date, "STOP")
        row = {"run": "stop", "run_time": run_time, "signal_date": signal_date,
               "ticker": ticker, "order_id": cid}

        if open_sma920_stops(api, ticker):
            journal(dict(row, action=engine.SKIP, reason="stop order already open"))
            continue
        held_qty = positions.get(ticker)
        if held_qty is None:
            journal(dict(row, action=engine.SKIP, reason="position no longer held"))
            continue

        sig = date.fromisoformat(signal_date)
        bars, source, fetched_at = fetch_bars_with_fallback(api, [ticker], sig)
        df = bars.get(ticker)
        row.update(bar_source=source.get(ticker, ""), bar_fetched_at=fetched_at)
        if df is None or df.empty or df.index[-1] != sig:
            journal(dict(row, action=engine.SKIP, reason="no bar for signal date; stop NOT placed"))
            continue
        try:
            ind = engine.indicators(df)
            price = engine.stop_price(float(o["filled_avg_price"]), ind["atr14"])
        except ValueError as exc:
            journal(dict(row, action=engine.SKIP, reason=f"{exc}; stop NOT placed"))
            continue

        qty = fmt_qty(min(filled_qty, float(held_qty)))
        status = submit(api, {"symbol": ticker, "qty": qty, "side": "sell", "type": "stop",
                              "stop_price": f"{price:.2f}", "time_in_force": "gtc",
                              "client_order_id": cid})
        journal({**row, **ind, "action": "STOP",
                 "reason": f"protective stop for fill at {o['filled_avg_price']}",
                 "signal_date": signal_date, "shares": qty, "stop_price": f"{price:.2f}",
                 "status": status})

    if found == 0:
        print("No SMA920 BUY orders filled today.")


# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="SMA 9/20 crossover bot (Alpaca paper)")
    parser.add_argument("run", choices=["signal", "stop"],
                        help="signal = Run A (8:00 PM ET); stop = Run B (9:35 AM ET)")
    args = parser.parse_args(argv)
    api = Alpaca(*load_credentials())
    try:
        if args.run == "signal":
            run_signal(api)
        else:
            run_stop(api)
    except (AlpacaError, RuntimeError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
