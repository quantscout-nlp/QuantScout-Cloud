"""Offline tests for volatility_exits. Run: python -m unittest discover tests"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from volatility_exits import (ExitConfig, TrailState, build_exit_plan,  # noqa: E402
                              build_exit_plan_from_bars, compute_atr, compute_atr_pct,
                              dashboard_rows, render_html_table, update_trailing_stop)
from volatility_exits.alpaca_adapter import ExitManager, to_crypto_pair  # noqa: E402


def synthetic_bars(n=40, price=100.0, range_pct=2.0):
    """Flat bars whose true range is exactly range_pct of price."""
    half = price * range_pct / 200
    return [{"h": price + half, "l": price - half, "c": price} for _ in range(n)]


class ATRTests(unittest.TestCase):
    def test_constant_range(self):
        self.assertAlmostEqual(compute_atr(synthetic_bars(range_pct=2.0), 14), 2.0)
        _, pct, last = compute_atr_pct(synthetic_bars(price=50, range_pct=3.0), 14)
        self.assertAlmostEqual(pct, 3.0)
        self.assertEqual(last, 50)

    def test_gap_counts_in_true_range(self):
        bars = synthetic_bars(n=15, price=100, range_pct=0.0)
        bars.append({"high": 110, "low": 110, "close": 110})   # long keys too
        # Last TR = 10 (gap); Wilder: (0*13 + 10)/14
        self.assertAlmostEqual(compute_atr(bars, 14), 10 / 14)

    def test_needs_enough_bars(self):
        with self.assertRaises(ValueError):
            compute_atr(synthetic_bars(n=14), 14)


class PlanTests(unittest.TestCase):
    def test_volatile_ticker_gets_wider_exits_than_stable(self):
        leu = build_exit_plan("LEU", 100, atr_pct=5.5)
        cost = build_exit_plan("COST", 100, atr_pct=1.3)
        self.assertEqual(leu.sector, "Energy")
        self.assertEqual(cost.sector, "Consumer Staples")
        self.assertGreater(leu.sl_pct, cost.sl_pct)
        self.assertGreater(leu.tp_pct, cost.tp_pct)
        self.assertAlmostEqual(leu.sl_pct, 8.25)   # 1.5 x 5.5
        self.assertAlmostEqual(cost.sl_pct, 1.3)   # 1.0 x 1.3
        self.assertAlmostEqual(cost.tp_pct, 1.95)  # 1.5 x 1.3

    def test_each_approved_sector_multiplier(self):
        cases = {"COST": (1.0, 1.5), "NVDA": (1.5, 2.5), "XOM": (1.5, 2.5),
                 "NEM": (2.0, 3.0), "MRNA": (2.0, 3.5), "COIN": (2.5, 4.0)}
        for sym, (k_sl, k_tp) in cases.items():
            p = build_exit_plan(sym, 100, atr_pct=2.0)
            self.assertEqual((p.k_sl, p.k_tp), (k_sl, k_tp), sym)
            self.assertAlmostEqual(p.sl_pct, k_sl * 2.0)
            self.assertAlmostEqual(p.tp_pct, k_tp * 2.0)

    def test_long_prices(self):
        p = build_exit_plan("COST", 900.0, atr_pct=1.3)
        self.assertEqual(p.stop_price, 888.30)   # 900 x (1 - 1.3%)
        self.assertEqual(p.take_profit_price, 917.55)
        self.assertGreaterEqual(p.reward_risk, 1.5 - 1e-9)

    def test_short_prices_mirror(self):
        p = build_exit_plan("NVDA", 100.0, atr_pct=2.0, side="short")
        self.assertEqual(p.stop_price, 103.0)
        self.assertEqual(p.take_profit_price, 95.0)

    def test_clamps(self):
        quiet = build_exit_plan("SPY", 500, atr_pct=0.4)          # 0.4% SL -> 0.75% floor
        self.assertAlmostEqual(quiet.sl_pct, 0.75)
        self.assertGreaterEqual(quiet.tp_pct, 1.5 * 0.75)
        wild = build_exit_plan("COIN", 100, atr_pct=9.0)           # 22.5% SL -> 12% cap
        self.assertAlmostEqual(wild.sl_pct, 12.0)
        self.assertAlmostEqual(wild.tp_pct, 20.0)                  # 36% -> 20% cap
        self.assertGreaterEqual(wild.reward_risk, 1.5)
        self.assertTrue(wild.adjustments)

    def test_rr_enforced_when_tp_cap_binds(self):
        cfg = ExitConfig(tp_max_pct=10.0)
        p = build_exit_plan("COIN", 100, atr_pct=9.0, config=cfg)
        self.assertAlmostEqual(p.tp_pct, 10.0)
        self.assertAlmostEqual(p.sl_pct, 10.0 / 1.5, places=3)

    def test_unknown_ticker_uses_volatility_tier(self):
        self.assertEqual(build_exit_plan("ZZZQ", 10, atr_pct=1.5).sector, "Low-Vol Tier")
        self.assertEqual(build_exit_plan("ZZZQ", 10, atr_pct=8.0).sector, "Extreme-Vol Tier")
        self.assertEqual(build_exit_plan("ZZZQ", 10, atr_pct=8.0).sector_source, "volatility_tier")

    def test_override_and_crypto(self):
        p = build_exit_plan("LEU", 100, atr_pct=5, sector_overrides={"LEU": "Mining"})
        self.assertEqual((p.sector, p.sector_source), ("Mining", "override"))
        self.assertEqual(build_exit_plan("BTC/USD", 90000, atr_pct=3).sector, "Crypto")
        self.assertEqual(build_exit_plan("BTCUSD", 90000, atr_pct=3, asset_class="crypto").sector, "Crypto")

    def test_sub_dollar_rounding(self):
        p = build_exit_plan("ZZZQ", 0.5, atr_pct=10)
        self.assertEqual(p.stop_price, round(p.stop_price, 4))
        self.assertLess(p.stop_price, 0.5)

    def test_from_bars(self):
        p = build_exit_plan_from_bars("COST", 100, synthetic_bars(range_pct=1.2))
        self.assertAlmostEqual(p.atr_pct, 1.2)


class TrailingTests(unittest.TestCase):
    def setUp(self):
        # NVDA at 100, ATR 2% -> SL 3% (97), TP 5% (105), trail 3%, lock at +3%.
        self.plan = build_exit_plan("NVDA", 100.0, atr_pct=2.0)
        self.state = TrailState.from_plan(self.plan)

    def test_no_change_before_lock(self):
        s, u = update_trailing_stop(self.state, 102.0)
        self.assertFalse(u.changed)
        self.assertFalse(s.locked)
        self.assertEqual(s.current_stop, 97.0)

    def test_lock_sets_half_percent_floor(self):
        s, u = update_trailing_stop(self.state, 103.0)
        self.assertTrue(u.changed and s.locked)
        # trail from 103 at 3% = 99.91 < floor 100.50 -> floor wins
        self.assertEqual(u.new_stop, 100.5)

    def test_trails_up_and_never_down(self):
        s, _ = update_trailing_stop(self.state, 103.0)
        s, u = update_trailing_stop(s, 110.0)
        self.assertEqual(u.new_stop, 106.7)       # 110 x 0.97
        s, u = update_trailing_stop(s, 108.0)     # pullback
        self.assertFalse(u.changed)
        self.assertEqual(s.current_stop, 106.7)

    def test_small_moves_skipped(self):
        s, _ = update_trailing_stop(self.state, 103.0)
        s, _ = update_trailing_stop(s, 110.0)
        s, u = update_trailing_stop(s, 110.05)    # +0.05 improvement < 0.10% step
        self.assertFalse(u.changed)

    def test_exit_when_through_stop(self):
        _, u = update_trailing_stop(self.state, 96.5)
        self.assertTrue(u.exit_now)

    def test_short_side(self):
        plan = build_exit_plan("NVDA", 100.0, atr_pct=2.0, side="short")
        s = TrailState.from_plan(plan)
        s, u = update_trailing_stop(s, 97.0)
        self.assertTrue(s.locked)
        self.assertEqual(u.new_stop, 99.5)        # entry -0.5%
        s, u = update_trailing_stop(s, 90.0)
        self.assertEqual(u.new_stop, 92.7)        # 90 x 1.03

    def test_state_roundtrip(self):
        s, _ = update_trailing_stop(self.state, 104.0)
        self.assertEqual(TrailState.from_dict(json.loads(json.dumps(s.to_dict()))), s)


class FakeClient:
    """Stands in for AlpacaClient; records the calls ExitManager makes."""
    def __init__(self, positions, orders=None, bars=None):
        self.positions, self.orders = positions, orders or []
        self.bars = bars or {}
        self.calls = []

    def get_daily_bars(self, symbols, lookback_bars=60):
        return {s: self.bars.get(s, synthetic_bars(range_pct=2.0)) for s in symbols}

    def get_positions(self):
        return self.positions

    def get_open_orders(self, symbol=None):
        return [o for o in self.orders if symbol is None or o["symbol"] == symbol]

    def replace_stop_price(self, order_id, stop):
        self.calls.append(("replace", order_id, stop))

    def submit_stop_order(self, symbol, qty, side, stop):
        self.calls.append(("stop", symbol, qty, side, stop))

    def cancel_order(self, oid):
        self.calls.append(("cancel", oid))

    def close_position(self, symbol):
        self.calls.append(("close", symbol))


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "state.json")
        self.journal = os.path.join(self.tmp, "journal.json")

    def pos(self, price, sym="NVDA", cls="us_equity"):
        return {"symbol": sym, "qty": "10", "side": "long", "avg_entry_price": "100",
                "current_price": str(price), "asset_class": cls}

    def test_adopts_and_replaces_existing_stop_leg(self):
        orders = [{"id": "tp1", "symbol": "NVDA", "side": "sell", "type": "limit", "status": "new"},
                  {"id": "sl1", "symbol": "NVDA", "side": "sell", "type": "stop", "status": "held"}]
        client = FakeClient([self.pos(100)], orders)
        mgr = ExitManager(client, state_path=self.state, journal_path=self.journal)
        mgr.sync()
        self.assertIn("NVDA", mgr.states)
        client.positions = [self.pos(103)]
        acts = mgr.sync()
        self.assertEqual(acts[0]["action"], "stop_moved")
        self.assertEqual(client.calls, [("replace", "sl1", 100.5)])
        with open(self.journal) as f:
            events = [r["event"] for r in json.load(f)]
        self.assertIn("exit_plan", events)
        self.assertIn("stop_moved", events)

    def test_never_stacks_second_sell(self):
        orders = [{"id": "tp1", "symbol": "NVDA", "side": "sell", "type": "limit", "status": "new"}]
        client = FakeClient([self.pos(100)], orders)
        mgr = ExitManager(client, state_path=self.state, journal_path=None)
        mgr.sync()
        client.positions = [self.pos(103)]
        acts = mgr.sync()
        self.assertEqual(acts[0]["action"], "conflict")
        self.assertEqual(client.calls, [])
        self.assertFalse(mgr.states["NVDA"].locked)   # retried next loop

    def test_places_stop_when_no_exit_order(self):
        client = FakeClient([self.pos(100)])
        mgr = ExitManager(client, state_path=self.state, journal_path=None)
        mgr.sync()
        client.positions = [self.pos(103)]
        mgr.sync()
        self.assertEqual(client.calls, [("stop", "NVDA", "10.0", "sell", 100.5)])

    def test_dry_run_changes_no_orders(self):
        client = FakeClient([self.pos(100)], [{"id": "sl1", "symbol": "NVDA", "side": "sell",
                                               "type": "stop", "status": "held"}])
        mgr = ExitManager(client, state_path=self.state, journal_path=None)
        mgr.sync(dry_run=True)
        client.positions = [self.pos(103)]
        mgr.sync(dry_run=True)
        client.positions = [self.pos(90)]
        acts = mgr.sync(dry_run=True)
        self.assertEqual(acts[0]["action"], "exit")
        self.assertEqual(client.calls, [])

    def test_exit_cancels_legs_then_closes(self):
        orders = [{"id": "sl1", "symbol": "NVDA", "side": "sell", "type": "stop", "status": "held"}]
        client = FakeClient([self.pos(100)], orders)
        mgr = ExitManager(client, state_path=self.state, journal_path=None)
        mgr.sync()
        client.positions = [self.pos(96)]
        mgr.sync()
        self.assertEqual(client.calls, [("cancel", "sl1"), ("close", "NVDA")])

    def test_closed_positions_are_forgotten_and_state_persists(self):
        client = FakeClient([self.pos(100)])
        ExitManager(client, state_path=self.state, journal_path=None).sync()
        self.assertIn("NVDA", ExitManager(client, state_path=self.state, journal_path=None).states)
        client.positions = []
        mgr = ExitManager(client, state_path=self.state, journal_path=None)
        mgr.sync()
        self.assertEqual(mgr.states, {})

    def test_crypto_software_take_profit(self):
        client = FakeClient([self.pos(100, sym="BTCUSD", cls="crypto")],
                            bars={"BTC/USD": synthetic_bars(range_pct=2.0)})
        mgr = ExitManager(client, state_path=self.state, journal_path=None)
        mgr.sync()
        self.assertEqual(mgr.states["BTCUSD"].sector, "Crypto")
        client.positions = [self.pos(200, sym="BTCUSD", cls="crypto")]
        acts = mgr.sync()
        self.assertEqual(acts[0]["action"], "exit")
        self.assertIn(("close", "BTCUSD"), client.calls)

    def test_journal_appends_to_jsonl(self):
        with open(self.journal, "w") as f:
            f.write(json.dumps({"event": "old"}) + "\n")
        mgr = ExitManager(FakeClient([]), state_path=self.state, journal_path=self.journal)
        mgr.journal("x", {"a": 1})
        with open(self.journal) as f:
            self.assertEqual(len(f.read().strip().splitlines()), 2)

    def test_crypto_pair(self):
        self.assertEqual(to_crypto_pair("BTCUSD"), "BTC/USD")
        self.assertEqual(to_crypto_pair("ETH/USD"), "ETH/USD")


class DashboardTests(unittest.TestCase):
    def test_rows_and_html(self):
        s = TrailState.from_plan(build_exit_plan("LEU", 100.0, atr_pct=5.5))
        rows = dashboard_rows([s], {"LEU": 104.0})
        self.assertEqual(rows[0]["sector"], "Energy")
        self.assertEqual(rows[0]["atr_pct"], 5.5)
        self.assertEqual(rows[0]["pnl_pct"], 4.0)
        page = render_html_table(rows)
        self.assertIn("LEU", page)
        self.assertNotIn("<script", page)
        self.assertIn("No open positions", render_html_table([]))


if __name__ == "__main__":
    unittest.main()
