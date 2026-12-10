"""PHASE 1 checks for sma920_engine.py.  Run:  python -m pytest -q"""
import pandas as pd
import pytest

import sma920_engine as eng


def make_bars(closes, start="2026-01-02", volume=1_000_000):
    dates = pd.bdate_range(start=start, periods=len(closes))
    return pd.DataFrame(
        {"volume": [volume] * len(closes),
         "open": closes,
         "high": [c + 0.5 for c in closes],
         "low": [c - 0.5 for c in closes],
         "close": closes},
        index=[d.date() for d in dates],
    )


BULLISH = [10.0] * 20 + [12.0]                 # cross on T, Close > SMA9
CROSS_ON_PREV = [10.0] * 20 + [12.0, 12.0]     # cross happened on T-1
# Cross on T while Close(T) < SMA9(T): a low close drops out of the SMA9 window.
CROSS_BELOW_SMA9 = [10.0] * 12 + [1.0] + [10.0] * 8 + [9.9]
BEARISH = [10.0] * 20 + [8.0]                  # bearish cross on T
FLAT = [10.0] * 21


def one(decisions, ticker):
    return [d for d in decisions if d["ticker"] == ticker][0]


def test_bullish_cross_with_close_above_sma9_buys():
    d = one(eng.decide({"AAA": make_bars(BULLISH)}, set(), 50_000), "AAA")
    assert d["action"] == eng.BUY
    assert d["shares"] == 1500 // 12  # 125
    assert d["sma9_prev"] <= d["sma20_prev"] and d["sma9"] > d["sma20"]


def test_cross_on_previous_bar_produces_nothing():
    d = one(eng.decide({"AAA": make_bars(CROSS_ON_PREV)}, set(), 50_000), "AAA")
    assert d["action"] == eng.SKIP
    assert d["reason"] == "no bullish cross on T"


def test_bullish_cross_with_close_not_above_sma9_produces_nothing():
    bars = make_bars(CROSS_BELOW_SMA9)
    ind = eng.indicators(bars)
    assert ind["sma9_prev"] <= ind["sma20_prev"] and ind["sma9"] > ind["sma20"]
    assert ind["close"] <= ind["sma9"]
    d = one(eng.decide({"AAA": bars}, set(), 50_000), "AAA")
    assert d["action"] == eng.SKIP
    assert d["reason"] == "Close(T) <= SMA9(T)"


def test_bearish_cross_on_held_ticker_sells():
    assert eng.indicators(make_bars(BEARISH))["close"] < eng.indicators(make_bars(BEARISH))["sma9"]
    d = one(eng.decide({"AAA": make_bars(BEARISH)}, {"AAA"}, 50_000), "AAA")
    assert d["action"] == eng.SELL
    assert d["shares"] is None


def test_bearish_cross_with_close_not_below_sma9_holds():
    # Mirror of CROSS_BELOW_SMA9: bearish cross on T while Close(T) > SMA9(T).
    bars = make_bars([10.0] * 12 + [19.0] + [10.0] * 8 + [10.1])
    ind = eng.indicators(bars)
    assert ind["sma9_prev"] >= ind["sma20_prev"] and ind["sma9"] < ind["sma20"]
    assert ind["close"] >= ind["sma9"]
    d = one(eng.decide({"AAA": bars}, {"AAA"}, 50_000), "AAA")
    assert d["action"] == eng.HOLD
    assert d["reason"] == "held; bearish cross on T but Close(T) >= SMA9(T)"


def test_held_ticker_without_bearish_cross_holds():
    d = one(eng.decide({"AAA": make_bars(FLAT)}, {"AAA"}, 50_000), "AAA")
    assert d["action"] == eng.HOLD


def test_cross_exit_disabled_never_sells():
    d = one(eng.decide({"AAA": make_bars(BEARISH)}, {"AAA"}, 50_000, cross_exit=False), "AAA")
    assert d["action"] == eng.HOLD


def test_fewer_than_21_bars_skips():
    d = one(eng.decide({"AAA": make_bars(BULLISH[1:])}, set(), 50_000), "AAA")
    assert d["action"] == eng.SKIP
    assert "insufficient data" in d["reason"]


def test_held_ticker_without_data_skips():
    d = one(eng.decide({}, {"AAA"}, 50_000), "AAA")
    assert d["action"] == eng.SKIP


def test_same_inputs_give_identical_output():
    bars = {"BBB": make_bars(BULLISH), "AAA": make_bars(BEARISH),
            "CCC": make_bars(CROSS_ON_PREV), "DDD": make_bars(CROSS_BELOW_SMA9)}
    first = eng.decide(bars, {"AAA"}, 50_000)
    second = eng.decide(bars, {"AAA"}, 50_000)
    assert first == second


def test_exits_first_then_entries_alphabetical():
    bars = {"ZZZ": make_bars(BULLISH), "MMM": make_bars(BULLISH),
            "AAA": make_bars(BULLISH), "QQQ": make_bars(BEARISH)}
    order = [d["ticker"] for d in eng.decide(bars, {"QQQ"}, 50_000)]
    assert order == ["QQQ", "AAA", "MMM", "ZZZ"]


def test_buying_power_reduced_in_alphabetical_order():
    bars = {"BBB": make_bars(BULLISH), "AAA": make_bars(BULLISH)}
    # One order costs 125 * 12 = 1500; only one fits. Equal volume -> ticker breaks the tie.
    out = eng.decide(bars, set(), 2_000)
    assert one(out, "AAA")["action"] == eng.BUY
    assert one(out, "BBB")["action"] == eng.SKIP
    assert one(out, "BBB")["reason"].startswith("insufficient buying power")


def test_price_above_trade_size_skips():
    closes = [2000.0] * 20 + [2400.0]
    d = one(eng.decide({"AAA": make_bars(closes)}, set(), 50_000), "AAA")
    assert d["action"] == eng.SKIP
    assert d["shares"] == 0


def test_extra_history_does_not_change_result():
    short = make_bars(BULLISH)
    long = make_bars([50.0] * 40 + BULLISH, start="2025-11-03")
    a, b = eng.indicators(short), eng.indicators(long)
    a.pop("signal_date"), b.pop("signal_date")
    assert a == b


def test_atr14_simple_average_of_true_range():
    ind = eng.indicators(make_bars(BULLISH))
    # 13 bars with TR 1.0, last bar TR = max(1.0, |12.5-10|, |11.5-10|) = 2.5
    assert ind["atr14"] == pytest.approx((13 * 1.0 + 2.5) / 14)


def test_stop_price_rounded_to_cent():
    assert eng.stop_price(100.0, 1.2345) == 97.53   # 100 - 2.469 = 97.531
    assert eng.stop_price(50.0, 0.0025) == 50.00    # 49.995 rounds half up
    assert eng.stop_price(50.0, 0.0035) == 49.99    # 49.993 rounds down
    with pytest.raises(ValueError):
        eng.stop_price(1.0, 1.0)


def test_client_order_id_round_trip():
    cid = eng.client_order_id("TSLA", "2026-12-02", "BUY")
    assert cid == "SMA920-TSLA-2026-12-02-BUY"
    assert eng.parse_client_order_id(cid) == ("TSLA", "2026-12-02", "BUY")
    assert eng.parse_client_order_id("OTHER-TSLA-2026-12-02-BUY") is None


def test_watchlist_is_sorted_and_unique():
    assert eng.WATCHLIST == sorted(set(eng.WATCHLIST))


def test_parse_watchlist_cleans_sorts_dedupes():
    text = "tsla, AMD\nbrk-b  # comment\nBAD$ AMD 12345 toolongsym\n# NOPE\nbrk/b"
    assert eng.parse_watchlist(text) == ["AMD", "BRK.B", "TSLA"]


def test_load_watchlist_file_and_fallback(tmp_path):
    f = tmp_path / "w.txt"
    f.write_text("zzz\naaa\nZZZ")
    assert eng.load_watchlist(str(f)) == ["AAA", "ZZZ"]
    assert eng.load_watchlist(str(tmp_path / "missing.txt")) == sorted(eng.FALLBACK_WATCHLIST)


def test_below_min_price_skips():
    closes = [3.0] * 20 + [4.0]          # bullish cross, Close 4.00 < 5.00
    d = one(eng.decide({"AAA": make_bars(closes)}, set(), 50_000), "AAA")
    assert d["action"] == eng.SKIP
    assert d["reason"] == "Close(T) < min price"


def test_buys_ranked_by_dollar_volume_not_alphabet(monkeypatch):
    monkeypatch.setattr(eng, "MIN_AVG_DOLLAR_VOLUME", 0.0)   # isolate ranking from the floor
    bars = {"AAA": make_bars(BULLISH, volume=1_000), "BBB": make_bars(BULLISH, volume=9_000_000),
            "CCC": make_bars(BULLISH, volume=500_000)}
    out = eng.decide(bars, set(), 2_000)                 # buying power for exactly one order
    assert [d["ticker"] for d in out] == ["BBB", "CCC", "AAA"]
    assert one(out, "BBB")["action"] == eng.BUY
    assert "rank 1" in one(out, "BBB")["reason"]
    assert one(out, "CCC")["reason"].startswith("insufficient buying power")


def test_position_cap_limits_buys():
    bars = {f"T{i:02d}": make_bars(BULLISH, volume=1_000_000 + i) for i in range(30)}
    held = {f"H{i:02d}" for i in range(15)}              # 15 held -> 5 free slots
    held_bars = {h: make_bars(FLAT) for h in held}
    out = eng.decide({**bars, **held_bars}, held, 1_000_000)
    buys = [d for d in out if d["action"] == eng.BUY]
    assert len(buys) == 5
    assert [d["ticker"] for d in buys] == [f"T{i:02d}" for i in (29, 28, 27, 26, 25)]
    capped = [d for d in out if d["action"] == eng.SKIP and d["reason"].startswith("position cap")]
    assert len(capped) == 25


def test_sell_frees_a_slot():
    held = {f"H{i:02d}" for i in range(20)}
    held_bars = {h: make_bars(FLAT) for h in held}
    held_bars["H00"] = make_bars(BEARISH)                # sells at the next open
    out = eng.decide({**held_bars, "NEW": make_bars(BULLISH)}, held, 1_000_000)
    assert one(out, "H00")["action"] == eng.SELL
    assert one(out, "NEW")["action"] == eng.BUY


def test_full_book_buys_nothing():
    held = {f"H{i:02d}" for i in range(20)}
    held_bars = {h: make_bars(FLAT) for h in held}
    out = eng.decide({**held_bars, "NEW": make_bars(BULLISH)}, held, 1_000_000)
    assert one(out, "NEW")["action"] == eng.SKIP
    assert one(out, "NEW")["reason"].startswith("position cap reached")


def test_dollar_volume_floor(monkeypatch):
    monkeypatch.setattr(eng, "MIN_AVG_DOLLAR_VOLUME", 10_000_000)
    bars = {"LOW": make_bars(BULLISH, volume=1_000), "HIGH": make_bars(BULLISH, volume=5_000_000)}
    out = eng.decide(bars, set(), 50_000)
    assert one(out, "LOW")["reason"] == "20-day avg dollar volume below floor"
    assert one(out, "HIGH")["action"] == eng.BUY


def test_missing_volume_column_skips():
    bars = make_bars(BULLISH).drop(columns=["volume"])
    d = one(eng.decide({"AAA": bars}, set(), 50_000), "AAA")
    assert d["action"] == eng.SKIP and d["reason"] == "missing volume data"


def test_adv20_uses_last_20_bars():
    ind = eng.indicators(make_bars(BULLISH, volume=1_000))
    expected = (19 * 10.0 * 1_000 + 12.0 * 1_000) / 20
    assert ind["adv20"] == pytest.approx(expected)


def test_unowned_position_is_never_sold_and_keeps_its_slot():
    held = {f"H{i:02d}" for i in range(20)}
    held_bars = {h: make_bars(FLAT) for h in held}
    held_bars["H00"] = make_bars(BEARISH)               # bearish cross, but not ours
    bars = {**held_bars, "NEW": make_bars(BULLISH)}
    out = eng.decide(bars, held, 1_000_000, exit_eligible=held - {"H00"})
    assert one(out, "H00")["action"] == eng.HOLD
    assert one(out, "NEW")["action"] == eng.SKIP
    assert one(out, "NEW")["reason"].startswith("position cap reached")


def test_owned_position_still_sells_when_eligible():
    held_bars = {"AAA": make_bars(BEARISH)}
    out = eng.decide(held_bars, {"AAA"}, 50_000, exit_eligible={"AAA"})
    assert one(out, "AAA")["action"] == eng.SELL
