"""Run:  python -m pytest -q   (from sma920/webdash)"""
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

import app

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sma920_engine as engine  # noqa: E402


def test_classify_triggers():
    assert app.classify(12, 11, 10, 9, 10) == "BUY"
    assert app.classify(10.5, 11, 10, 9, 10) == "CROSS UP - WAIT"
    assert app.classify(8, 9, 10, 11, 10) == "SELL"
    assert app.classify(9.5, 9, 10, 11, 10) == "CROSS DOWN - WAIT"
    assert app.classify(12, 11, 10, 11, 10) == "UPTREND"
    assert app.classify(12, 9, 10, 9, 10) == "DOWNTREND"


def test_row_matches_bot_engine():
    closes = [20 + (i % 7) * 0.7 + i * 0.05 for i in range(60)]
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(60)]
    row = app.make_row("AAA", [(d, c, 1_000_000.0) for d, c in zip(days, closes)], None)
    ind = engine.indicators(pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes,
         "volume": [1_000_000.0] * 60}, index=days))
    for name in ("close", "sma9", "sma20", "sma9_prev", "sma20_prev", "adv20"):
        assert abs(row[name] - ind[name]) < 1e-6, name
    assert abs(row["sma50"] - sum(closes[-50:]) / 50) < 1e-9


def test_watchlist_matches_bot():
    assert app.load_watchlist() == engine.WATCHLIST


def test_app_never_writes_to_alpaca():
    source = Path(app.__file__).read_text(encoding="utf-8")
    assert "/v2/orders" not in source and 'method="POST"' not in source
