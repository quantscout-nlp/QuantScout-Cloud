# region imports
from AlgorithmImports import *
# endregion
"""
SMA 9 / SMA 20 crossover backtest for QuantConnect (PHASE 3).

Upload sma920_engine.py into the same QuantConnect project, unchanged. This
algorithm calls the same decide(), indicators() and stop_price() functions
that the Alpaca bot uses.

Project parameter "version":
  A = strategy rules: bearish cross with Close < SMA9 exit + 2 x ATR14 protective stop (default)
  B = fixed bracket: 1% stop-loss / 2% take-profit, no cross exit
"""
import hashlib
from collections import deque

import pandas as pd

import sma920_engine as engine
import watchlist_data  # QC cloud does not accept .txt; generated from universal_watchlist.txt

engine.WATCHLIST = list(watchlist_data.WATCHLIST)

START_DATE = (2020, 1, 1)
END_DATE = (2026, 11, 30)   # fixed window so repeat runs see identical data
STARTING_CASH = 50000
BAR_HISTORY = 30
BRACKET_STOP_PCT = 0.01
BRACKET_TARGET_PCT = 0.02


class Sma920Crossover(QCAlgorithm):

    def initialize(self):
        self._version = str(self.get_parameter("version", "A")).strip().upper()
        if self._version not in ("A", "B"):
            raise ValueError(f"parameter 'version' must be A or B, got {self._version}")

        if len(engine.WATCHLIST) != 138:
            raise ValueError(f"expected the 138-symbol watchlist, got {len(engine.WATCHLIST)}")
        self.log(f"SMA920 WATCHLIST | {len(engine.WATCHLIST)} symbols")

        self.set_start_date(*START_DATE)
        self.set_end_date(*END_DATE)
        self.set_cash(STARTING_CASH)

        self._symbol = {}
        self._ticker_of = {}
        for ticker in engine.WATCHLIST:
            equity = self.add_equity(ticker, Resolution.DAILY)
            equity.set_data_normalization_mode(DataNormalizationMode.SPLIT_ADJUSTED)
            equity.set_fee_model(ConstantFeeModel(0))  # Alpaca is commission-free
            self._symbol[ticker] = equity.symbol
            self._ticker_of[equity.symbol] = ticker

        self._bars = {t: deque(maxlen=BAR_HISTORY) for t in engine.WATCHLIST}
        self._pending_atr = {}
        self._stop_ticket = {}
        self._target_ticket = {}
        self._fills = []
        self._double_fills = 0   # stop and target both filled on one bar (B only)

        self.set_warm_up(BAR_HISTORY, Resolution.DAILY)

    # ------------------------------------------------------------------
    def on_data(self, data: Slice):
        session = None
        for symbol, bar in data.bars.items():
            ticker = self._ticker_of.get(symbol)
            if ticker is None or bar.is_fill_forward:
                continue
            d = bar.time.date()
            self._bars[ticker].append((d, float(bar.open), float(bar.high),
                                       float(bar.low), float(bar.close), float(bar.volume)))
            session = d if session is None or d > session else session

        if self.is_warming_up or session is None:
            return

        usable = {}
        for ticker in engine.WATCHLIST:
            rows = self._bars[ticker]
            if rows and rows[-1][0] == session:
                usable[ticker] = pd.DataFrame(
                    list(rows), columns=["date", "open", "high", "low", "close", "volume"]).set_index("date")

        held = {t for t, s in self._symbol.items() if self.portfolio[s].invested}
        buying_power = float(self.portfolio.margin_remaining)

        for d in engine.decide(usable, held, buying_power, cross_exit=(self._version == "A")):
            if d["action"] == engine.SELL:
                self._exit(d)
            elif d["action"] == engine.BUY:
                self._enter(d)

    def _enter(self, d):
        ticker = d["ticker"]
        self._pending_atr[ticker] = d["atr14"]
        self.market_on_open_order(self._symbol[ticker], d["shares"],
                                  tag=engine.client_order_id(ticker, d["signal_date"], engine.BUY))

    def _exit(self, d):
        ticker = d["ticker"]
        symbol = self._symbol[ticker]
        self._cancel(self._stop_ticket.pop(ticker, None))
        self._cancel(self._target_ticket.pop(ticker, None))
        qty = self.portfolio[symbol].quantity
        if qty > 0:
            self.market_on_open_order(symbol, -qty,
                                      tag=engine.client_order_id(ticker, d["signal_date"], engine.SELL))

    @staticmethod
    def _cancel(ticket):
        if ticket is not None and ticket.status not in (OrderStatus.FILLED, OrderStatus.CANCELED):
            ticket.cancel()

    # ------------------------------------------------------------------
    def on_order_event(self, order_event: OrderEvent):
        if order_event.status != OrderStatus.FILLED:
            return
        order = self.transactions.get_order_by_id(order_event.order_id)
        parsed = engine.parse_client_order_id(order.tag or "")
        if not parsed:
            return
        ticker, signal_date, action = parsed
        self._fills.append(f"{self.time:%Y-%m-%d}|{order.tag}|"
                           f"{order_event.fill_quantity}|{order_event.fill_price:.4f}")

        if action == engine.BUY:
            self._protect(ticker, signal_date, order_event)
        elif action == "STOP":
            self._stop_ticket.pop(ticker, None)
            self._cancel(self._target_ticket.pop(ticker, None))
            self._flatten_if_short(ticker, signal_date)
        elif action == "TARGET":
            self._target_ticket.pop(ticker, None)
            self._cancel(self._stop_ticket.pop(ticker, None))
            self._flatten_if_short(ticker, signal_date)

    def _flatten_if_short(self, ticker, signal_date):
        # One-cancels-other guard: on a daily bar LEAN can fill both the stop and
        # the target before the cancel lands, leaving a short. Long only, so close it.
        symbol = self._symbol[ticker]
        qty = self.portfolio[symbol].quantity
        if qty < 0:
            self._double_fills += 1
            self.market_order(symbol, -qty, tag=engine.client_order_id(ticker, signal_date, "FLAT"))

    def _protect(self, ticker, signal_date, order_event):
        symbol = self._symbol[ticker]
        qty = self.portfolio[symbol].quantity
        fill = float(order_event.fill_price)
        atr14 = self._pending_atr.pop(ticker, None)
        if qty <= 0:
            return

        if self._version == "A":
            if atr14 is None:
                self.log(f"{ticker}: no ATR14 recorded for fill; stop NOT placed")
                return
            try:
                price = engine.stop_price(fill, atr14)
            except ValueError as exc:
                self.log(f"{ticker}: {exc}; stop NOT placed")
                return
            self._stop_ticket[ticker] = self.stop_market_order(
                symbol, -qty, price, tag=engine.client_order_id(ticker, signal_date, "STOP"))
        else:
            stop = engine.round_cents(fill * (1 - BRACKET_STOP_PCT))
            target = engine.round_cents(fill * (1 + BRACKET_TARGET_PCT))
            self._stop_ticket[ticker] = self.stop_market_order(
                symbol, -qty, stop, tag=engine.client_order_id(ticker, signal_date, "STOP"))
            self._target_ticket[ticker] = self.limit_order(
                symbol, -qty, target, tag=engine.client_order_id(ticker, signal_date, "TARGET"))

    # ------------------------------------------------------------------
    def on_end_of_algorithm(self):
        trades = list(self.trade_builder.closed_trades)
        wins = [t.profit_loss for t in trades if t.profit_loss > 0]
        losses = [t.profit_loss for t in trades if t.profit_loss <= 0]
        n = len(trades)
        win_rate = len(wins) / n if n else 0.0
        avg_win = sum(wins) / len(wins) if wins else 0.0
        avg_loss = sum(losses) / len(losses) if losses else 0.0
        fingerprint = hashlib.sha256("\n".join(self._fills).encode()).hexdigest()[:16]

        summary = {
            "Version": self._version,
            "Symbols": str(len(engine.WATCHLIST)),
            "Double Fills": str(self._double_fills),
            "Trades": str(n),
            "Win Rate": f"{win_rate:.2%}",
            "Avg Win $": f"{avg_win:.2f}",
            "Avg Loss $": f"{avg_loss:.2f}",
            "Fill Fingerprint": fingerprint,
        }
        for name, value in summary.items():
            try:
                self.set_summary_statistic(name, value)
            except Exception:
                pass
        self.log("SMA920 SUMMARY | " + " | ".join(f"{k}: {v}" for k, v in summary.items()))
