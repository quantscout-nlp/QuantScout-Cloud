"""
SMA 9 / SMA 20 crossover strategy engine (PHASE 1).

Pure decision logic for the daily-bar, long-only SMA 9 / SMA 20 crossover
strategy. This module has no network calls, broker calls, file writes,
system-clock reads or environment-variable reads. Given the same inputs it
always returns the same outputs.

The Alpaca bot (sma920_bot.py) and the QuantConnect backtest (main.py) both
import this file unchanged, so live trading and backtesting use exactly the
same rules.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

# ---------------------------------------------------------------------------
# Parameters (named constants; change here only)
# ---------------------------------------------------------------------------
SMA_FAST = 9
SMA_SLOW = 20
ATR_LEN = 14
ATR_MULT = 2.0
TRADE_DOLLARS = 1500
MIN_BARS = 21  # SMA_SLOW bars for SMA20(T) plus one more for SMA20(T-1)
MIN_PRICE = 5.0            # skip any ticker whose Close(T) is below this
MAX_POSITIONS = 20         # cap on total open positions
ADV_LEN = 20               # bars in the average-dollar-volume ranking window
MIN_AVG_DOLLAR_VOLUME = 10_000_000.0  # liquidity floor on 20-day average dollar volume ($); 0 = off. Set to $10M (user-approved 2026-12-03)

ORDER_PREFIX = "SMA920"

# Fixed, version-controlled watchlist, loaded from universal_watchlist.txt
# (one ticker per line or comma/space separated; '#' starts a comment).
# Always sorted alphabetically and de-duplicated. If the file is missing the
# built-in fallback list below is used.
WATCHLIST_FILE = "universal_watchlist.txt"
FALLBACK_WATCHLIST = [
    "AMAT", "AMD", "ARM", "ASM", "CCJ", "COIN", "CRWD", "CRWV", "DASH", "DUOL",
    "FIG", "HOOD", "HPE", "IBIT", "INTC", "LEU", "LUNR", "LYFT", "MRVL", "MU",
    "NXE", "OKLO", "OPEN", "ORCL", "PLTR", "QS", "RDDT", "RGTI", "RIVN", "RKLB",
    "SHOP", "SMCI", "SMR", "SNOW", "SOC", "SOFI", "TEM", "TSLA", "TSM", "UBER",
    "UEC", "VST", "WULF",
]
_TICKER_RE = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")


def parse_watchlist(text: str) -> List[str]:
    """Tokens split on whitespace/commas; '#' comments; upper-cased; invalid dropped; sorted unique."""
    tickers = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        for token in re.split(r"[\s,;]+", line):
            token = token.strip().upper().replace("/", ".").replace("-", ".")
            if _TICKER_RE.match(token):
                tickers.add(token)
    return sorted(tickers)


def load_watchlist(path: Optional[str] = None) -> List[str]:
    file = Path(path) if path else Path(__file__).resolve().with_name(WATCHLIST_FILE)
    try:
        tickers = parse_watchlist(file.read_text(encoding="utf-8"))
    except OSError:
        tickers = []
    return tickers or sorted(FALLBACK_WATCHLIST)


WATCHLIST = load_watchlist()

BUY, SELL, HOLD, SKIP = "BUY", "SELL", "HOLD", "SKIP"

_CENT = Decimal("0.01")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def round_cents(value: float) -> float:
    """Round a price to the cent, halves rounded up (deterministic)."""
    return float(Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP))


def client_order_id(ticker: str, signal_date: str, action: str) -> str:
    """Idempotent order id: SMA920-{ticker}-{signal_date}-{action}."""
    return f"{ORDER_PREFIX}-{ticker}-{signal_date}-{action}"


def parse_client_order_id(cid: str) -> Optional[Tuple[str, str, str]]:
    """Inverse of client_order_id(). Returns (ticker, signal_date, action) or None."""
    prefix = ORDER_PREFIX + "-"
    if not cid or not cid.startswith(prefix):
        return None
    parts = cid[len(prefix):].rsplit("-", 4)  # ticker, yyyy, mm, dd, action
    if len(parts) != 5 or not parts[0]:
        return None
    ticker, yyyy, mm, dd, action = parts
    return ticker, f"{yyyy}-{mm}-{dd}", action


def _date_str(value) -> str:
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return str(value)[:10]


def _sma(values: List[float], length: int, end: int) -> float:
    """Simple average of `length` values ending at index `end` (inclusive)."""
    return math.fsum(values[end - length + 1:end + 1]) / length


# ---------------------------------------------------------------------------
# Indicators
# ---------------------------------------------------------------------------
def indicators(bars: pd.DataFrame) -> Dict:
    """
    Compute the strategy's indicator values for bar T (last row) and T-1.

    `bars` holds completed daily bars, oldest first, with columns
    open/high/low/close and dates as the index (or a 'date' column).
    Only the last MIN_BARS rows are used, so extra history never changes
    the result.

    Raises ValueError when there are not enough valid bars.
    """
    n = 0 if bars is None else len(bars)
    if n < MIN_BARS:
        raise ValueError(f"insufficient data ({n} bars, need {MIN_BARS})")

    df = bars.rename(columns=str.lower)
    for col in ("high", "low", "close"):
        if col not in df.columns:
            raise ValueError(f"missing column '{col}'")
    df = df.iloc[-MIN_BARS:]

    highs = [float(x) for x in df["high"]]
    lows = [float(x) for x in df["low"]]
    closes = [float(x) for x in df["close"]]
    for v in highs + lows + closes:
        if not math.isfinite(v) or v <= 0:
            raise ValueError("invalid bar values (NaN, zero or negative)")

    adv20 = None
    if "volume" in df.columns:
        volumes = [float(x) for x in df["volume"]]
        if all(math.isfinite(v) and v >= 0 for v in volumes):
            adv20 = math.fsum(c * v for c, v in zip(closes[-ADV_LEN:], volumes[-ADV_LEN:])) / ADV_LEN

    t = len(closes) - 1  # index of bar T
    p = t - 1            # index of bar T-1

    true_ranges = []
    for i in range(t - ATR_LEN + 1, t + 1):
        prev_close = closes[i - 1]
        true_ranges.append(max(highs[i] - lows[i],
                               abs(highs[i] - prev_close),
                               abs(lows[i] - prev_close)))

    dates = df["date"] if "date" in df.columns else df.index
    return {
        "signal_date": _date_str(dates[-1]),
        "close": closes[t],
        "sma9": _sma(closes, SMA_FAST, t),
        "sma20": _sma(closes, SMA_SLOW, t),
        "sma9_prev": _sma(closes, SMA_FAST, p),
        "sma20_prev": _sma(closes, SMA_SLOW, p),
        "atr14": math.fsum(true_ranges) / ATR_LEN,
        "adv20": adv20,
    }


def stop_price(fill_price: float, atr14: float) -> float:
    """Protective stop = fill price - ATR_MULT x ATR14(T), rounded to the cent."""
    price = (Decimal(str(fill_price)) - Decimal(str(ATR_MULT)) * Decimal(str(atr14)))
    price = price.quantize(_CENT, rounding=ROUND_HALF_UP)
    if price <= 0:
        raise ValueError(f"stop price {price} is not positive (fill {fill_price}, ATR14 {atr14})")
    return float(price)


# ---------------------------------------------------------------------------
# Decision function
# ---------------------------------------------------------------------------
def _record(ticker: str, action: str, reason: str, ind: Optional[Dict] = None,
            shares: Optional[int] = None) -> Dict:
    ind = ind or {}
    return {
        "ticker": ticker,
        "action": action,
        "shares": shares,
        "signal_date": ind.get("signal_date"),
        "close": ind.get("close"),
        "sma9": ind.get("sma9"),
        "sma20": ind.get("sma20"),
        "sma9_prev": ind.get("sma9_prev"),
        "sma20_prev": ind.get("sma20_prev"),
        "atr14": ind.get("atr14"),
        "adv20": ind.get("adv20"),
        "reason": reason,
    }


def decide(bars_by_ticker: Dict[str, pd.DataFrame],
           held_tickers: Iterable[str],
           buying_power: float,
           cross_exit: bool = True,
           exit_eligible: Optional[Iterable[str]] = None) -> List[Dict]:
    """
    Return one decision per ticker: exits first (alphabetical), then entries.
    Entry candidates that pass every filter are ranked by 20-day average dollar
    volume (highest first) and bought while open slots (MAX_POSITIONS minus
    positions held, plus those being sold) and buying power remain.

    bars_by_ticker : ticker -> DataFrame of completed daily bars, oldest first.
    held_tickers   : tickers currently held.
    buying_power   : available buying power; reduced by each BUY in order.
    cross_exit     : True = exit on bearish cross (strategy rules).
                     False = no cross exit (used only by backtest Version B).
    exit_eligible  : tickers this strategy may sell (those it opened). Held
                     tickers outside it are HOLD, still occupy a slot, and
                     never free one. None = every held ticker is eligible.

    Actions: BUY (shares set), SELL (full position; shares None),
    HOLD (held, no exit signal) or SKIP (with reason).
    """
    held = set(held_tickers)
    eligible = held if exit_eligible is None else held & set(exit_eligible)
    remaining = float(buying_power)
    decisions: List[Dict] = []

    # --- Exits first ---
    for ticker in sorted(held):
        try:
            ind = indicators(bars_by_ticker.get(ticker))
        except ValueError as exc:
            decisions.append(_record(ticker, SKIP, f"held; {exc}"))
            continue
        if not cross_exit:
            decisions.append(_record(ticker, HOLD, "held; cross exit disabled", ind))
            continue
        if ticker not in eligible:
            decisions.append(_record(ticker, HOLD, "held by another strategy; not ours to exit", ind))
            continue
        bearish = ind["sma9_prev"] >= ind["sma20_prev"] and ind["sma9"] < ind["sma20"]
        if bearish and ind["close"] < ind["sma9"]:   # price filter (user-approved 2026-12-10)
            decisions.append(_record(ticker, SELL, "bearish cross on T and Close(T) < SMA9(T)", ind))
        elif bearish:
            decisions.append(_record(ticker, HOLD, "held; bearish cross on T but Close(T) >= SMA9(T)", ind))
        else:
            decisions.append(_record(ticker, HOLD, "held; no bearish cross on T", ind))

    # --- Entries ---
    # Pass 1 (alphabetical): filter. Pass 2: rank survivors by 20-day average
    # dollar volume (highest first, ticker breaks ties) and fill open slots.
    candidates = []
    sells = sum(1 for d in decisions if d["action"] == SELL)
    slots = MAX_POSITIONS - (len(held) - sells)   # a SELL frees its slot at the same open
    for ticker in sorted(set(bars_by_ticker) - held):
        try:
            ind = indicators(bars_by_ticker[ticker])
        except ValueError as exc:
            decisions.append(_record(ticker, SKIP, str(exc)))
            continue
        if ind["close"] < MIN_PRICE:
            decisions.append(_record(ticker, SKIP, "Close(T) < min price", ind))
            continue
        if not ind["close"] > ind["sma9"]:
            decisions.append(_record(ticker, SKIP, "Close(T) <= SMA9(T)", ind))
            continue
        bullish = ind["sma9_prev"] <= ind["sma20_prev"] and ind["sma9"] > ind["sma20"]
        if not bullish:
            decisions.append(_record(ticker, SKIP, "no bullish cross on T", ind))
            continue
        if ind["adv20"] is None:
            decisions.append(_record(ticker, SKIP, "missing volume data", ind))
            continue
        if ind["adv20"] < MIN_AVG_DOLLAR_VOLUME:
            decisions.append(_record(ticker, SKIP, "20-day avg dollar volume below floor", ind))
            continue
        shares = math.floor(TRADE_DOLLARS / ind["close"])
        if shares == 0:
            decisions.append(_record(ticker, SKIP, "price above trade size (0 shares)", ind, 0))
            continue
        candidates.append((ticker, ind, shares))

    candidates.sort(key=lambda c: (-c[1]["adv20"], c[0]))
    for rank, (ticker, ind, shares) in enumerate(candidates, start=1):
        if slots <= 0:
            decisions.append(_record(ticker, SKIP, f"position cap reached (rank {rank})", ind, shares))
            continue
        cost = shares * ind["close"]
        if cost > remaining:
            decisions.append(_record(ticker, SKIP, f"insufficient buying power (rank {rank})", ind, shares))
            continue
        remaining -= cost
        slots -= 1
        decisions.append(_record(ticker, BUY,
                                 f"bullish cross on T, Close(T) > SMA9(T), rank {rank} by 20d dollar volume",
                                 ind, shares))

    return decisions
