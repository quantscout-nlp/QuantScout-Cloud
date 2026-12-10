"""Bot checks with a fake Alpaca client (no network)."""
import pandas as pd

import sma920_bot as bot

BEARISH = [10.0] * 20 + [8.0]


def bars():
    idx = [d.date() for d in pd.bdate_range("2026-10-01", periods=len(BEARISH))]
    return pd.DataFrame({"open": BEARISH, "high": [c + .5 for c in BEARISH],
                         "low": [c - .5 for c in BEARISH], "close": BEARISH,
                         "volume": [1_000_000] * len(BEARISH)}, index=idx)


class Fake:
    def __init__(self, fail_exit):
        self.fail_exit, self.posted, self.deleted = fail_exit, [], []
    def account(self): return {"buying_power": "100000"}
    def positions(self): return {"AAA": "100"}
    def position_qty(self, s): return "100"
    def get(self, path, params=None, base=None):
        if path.startswith("/v2/orders/"): return {"status": "canceled"}
        raise AssertionError(path)
    def delete(self, path): self.deleted.append(path)
    def post(self, path, body):
        self.posted.append(body)
        if self.fail_exit and body["time_in_force"] == "opg":
            raise bot.AlpacaError(403, "rejected")
        return {"id": "x"}
    def orders(self, **p):
        if p.get("status") == "open":
            return [{"id": "s1", "side": "sell", "type": "stop", "qty": "100", "stop_price": "9.50",
                     "client_order_id": "SMA920-AAA-2026-11-20-STOP"}]
        return [{"side": "buy", "filled_qty": "100", "client_order_id": "SMA920-AAA-2026-11-19-BUY"}]


def run(monkeypatch, tmp_path, fail_exit):
    monkeypatch.setattr(bot, "DRY_RUN", False)
    monkeypatch.setattr(bot, "JOURNAL_PATH", tmp_path / "j.csv")
    monkeypatch.setattr(bot, "last_completed_session", lambda api, now: bars().index[-1])
    monkeypatch.setattr(bot, "fetch_daily_bars", lambda *a, **k: {"AAA": bars()})
    monkeypatch.setattr(bot.engine, "WATCHLIST", ["AAA"])
    api = Fake(fail_exit)
    bot.run_signal(api)
    return api


def test_failed_exit_restores_the_stop(monkeypatch, tmp_path):
    api = run(monkeypatch, tmp_path, fail_exit=True)
    assert api.deleted == ["/v2/orders/s1"]
    restored = [o for o in api.posted if o["type"] == "stop"]
    assert len(restored) == 1
    assert restored[0]["stop_price"] == "9.50" and restored[0]["qty"] == "100"
    assert restored[0]["client_order_id"].endswith("-STOPR")


def test_successful_exit_does_not_restore(monkeypatch, tmp_path):
    api = run(monkeypatch, tmp_path, fail_exit=False)
    assert [o["time_in_force"] for o in api.posted] == ["opg"]


# --- massive.com backup for daily bars ----------------------------------------
class CalendarOnly:
    def get(self, path, params=None, base=None):
        assert path == "/v2/calendar"
        return [{"date": d.isoformat()} for d in bars().index]


def massive_rows():
    return [(d, r.open, r.high, r.low, r.close, r.volume) for d, r in bars().iterrows()]


def test_no_backup_call_when_alpaca_is_complete(monkeypatch):
    monkeypatch.setattr(bot, "fetch_daily_bars", lambda *a, **k: {"AAA": bars()})
    monkeypatch.setattr(bot.massive_bars, "fetch", lambda *a: (_ for _ in ()).throw(AssertionError("called")))
    got, source, _ = bot.fetch_bars_with_fallback(CalendarOnly(), ["AAA"], bars().index[-1])
    assert source == {"AAA": "alpaca-sip"}


def test_backup_fills_a_ticker_missing_the_last_bar(monkeypatch):
    monkeypatch.setattr(bot, "fetch_daily_bars", lambda *a, **k: {"AAA": bars(), "BBB": bars().iloc[:-1]})
    monkeypatch.setattr(bot.massive_bars, "fetch", lambda syms, dates: {s: massive_rows() for s in syms})
    got, source, fetched = bot.fetch_bars_with_fallback(CalendarOnly(), ["AAA", "BBB"], bars().index[-1])
    assert source == {"AAA": "alpaca-sip", "BBB": "massive.com"}
    assert got["BBB"].index[-1] == bars().index[-1] and fetched


def test_backup_used_when_alpaca_fails(monkeypatch):
    def down(*a, **k):
        raise bot.AlpacaError(0, "down")
    monkeypatch.setattr(bot, "fetch_daily_bars", down)
    monkeypatch.setattr(bot.massive_bars, "fetch", lambda syms, dates: {s: massive_rows() for s in syms})
    got, source, _ = bot.fetch_bars_with_fallback(CalendarOnly(), ["AAA"], bars().index[-1])
    assert source == {"AAA": "massive.com"}


def test_both_providers_down_raises(monkeypatch):
    def down(*a, **k):
        raise bot.AlpacaError(0, "down")
    monkeypatch.setattr(bot, "fetch_daily_bars", down)
    monkeypatch.setattr(bot.massive_bars, "fetch", down)
    try:
        bot.fetch_bars_with_fallback(CalendarOnly(), ["AAA"], bars().index[-1])
    except bot.AlpacaError:
        return
    raise AssertionError("expected AlpacaError")


def test_old_journal_layout_is_set_aside(monkeypatch, tmp_path):
    path = tmp_path / "j.csv"
    path.write_text("run,ticker\nsignal,OLD\n", encoding="utf-8")
    monkeypatch.setattr(bot, "JOURNAL_PATH", path)
    bot.journal({"ticker": "AAA", "action": "SKIP", "reason": "x", "bar_source": "massive.com"})
    assert path.read_text(encoding="utf-8").splitlines()[0] == ",".join(bot.JOURNAL_FIELDS)
    assert len(list(tmp_path.glob("j.*.old.csv"))) == 1
