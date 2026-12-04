"""Alpaca connection for the volatility exit engine.

* Daily bars for ATR come from Alpaca market data (stocks and crypto).
* Asset class (equity vs crypto) comes from Alpaca's asset endpoint.
* Entries go out as bracket orders carrying the ATR-based SL and TP.
* ExitManager.sync() runs the trailing stop / momentum lock each bot loop by
  replacing the existing stop leg. It never stacks a second sell order on a
  position: Alpaca paper accounts allow only one sell order per position.

Only dependency: requests.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

from .config import ExitConfig
from .core import (LONG, SHORT, ExitPlan, StopUpdate, TrailState, build_exit_plan,
                   compute_atr_pct, update_trailing_stop)

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"

OPEN_STATUSES = {"new", "accepted", "held", "pending_new", "partially_filled",
                 "pending_replace", "accepted_for_bidding", "calculated"}


class AlpacaError(RuntimeError):
    pass


def _first_env(*names: str) -> Optional[str]:
    for n in names:
        v = os.environ.get(n)
        if v:
            return v.strip()
    return None


def to_crypto_pair(symbol: str) -> str:
    """BTCUSD (positions endpoint) -> BTC/USD (data endpoint)."""
    if "/" in symbol:
        return symbol
    for quote in ("USDT", "USDC", "USD", "BTC"):
        if symbol.endswith(quote) and len(symbol) > len(quote):
            return f"{symbol[:-len(quote)]}/{quote}"
    return symbol


class AlpacaClient:
    def __init__(self, key_id: str, secret: str, paper: bool = True,
                 feed: str = "iex", timeout: float = 15.0):
        if not key_id or not secret:
            raise AlpacaError("Alpaca key id and secret are required")
        self.trade_url = PAPER_URL if paper else LIVE_URL
        self.feed = feed
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"APCA-API-KEY-ID": key_id,
                                     "APCA-API-SECRET-KEY": secret})

    @classmethod
    def from_env(cls, paper: bool = True, feed: Optional[str] = None) -> "AlpacaClient":
        """Reads the common key names: ALPACA_API_KEY / APCA_API_KEY_ID /
        ALPACA_ID and ALPACA_SECRET_KEY / APCA_API_SECRET_KEY / ALPACA_SECRET.
        ALPACA_DATA_FEED picks iex (free) or sip (paid)."""
        key = _first_env("ALPACA_API_KEY", "APCA_API_KEY_ID", "ALPACA_ID", "ALPACA_KEY")
        sec = _first_env("ALPACA_SECRET_KEY", "APCA_API_SECRET_KEY", "ALPACA_SECRET")
        return cls(key or "", sec or "", paper=paper,
                   feed=feed or os.environ.get("ALPACA_DATA_FEED", "iex"))

    # ---- HTTP -------------------------------------------------------------
    def _request(self, method: str, url: str, retries: int = 3, **kw) -> Any:
        last = ""
        for attempt in range(retries):
            try:
                r = self.session.request(method, url, timeout=self.timeout, **kw)
            except requests.RequestException as exc:
                last = str(exc)
            else:
                if r.status_code == 429 or r.status_code >= 500:
                    last = f"HTTP {r.status_code}: {r.text[:200]}"
                elif r.status_code >= 400:
                    raise AlpacaError(f"{method} {url} -> HTTP {r.status_code}: {r.text[:300]}")
                else:
                    return r.json() if r.content else None
            time.sleep(1.5 * (attempt + 1))
        raise AlpacaError(f"{method} {url} failed after {retries} tries: {last}")

    # ---- market data -----------------------------------------------------
    def get_daily_bars(self, symbols: List[str], lookback_bars: int = 60) -> Dict[str, List[Dict]]:
        """Oldest-to-newest daily bars per symbol. Crypto symbols need a slash."""
        stocks = [s for s in symbols if "/" not in s]
        cryptos = [s for s in symbols if "/" in s]
        # Calendar span wide enough to hold lookback_bars trading days.
        start = (datetime.now(timezone.utc) - timedelta(days=int(lookback_bars * 1.6) + 10)).strftime("%Y-%m-%d")
        out: Dict[str, List[Dict]] = {}
        if stocks:
            out.update(self._paged_bars(f"{DATA_URL}/v2/stocks/bars", stocks, start,
                                        {"feed": self.feed, "adjustment": "split"}))
        if cryptos:
            out.update(self._paged_bars(f"{DATA_URL}/v1beta3/crypto/us/bars", cryptos, start, {}))
        return {s: bars[-lookback_bars:] for s, bars in out.items()}

    def _paged_bars(self, url: str, symbols: List[str], start: str, extra: Dict) -> Dict[str, List[Dict]]:
        out: Dict[str, List[Dict]] = {}
        for i in range(0, len(symbols), 50):   # keep query strings short
            chunk = symbols[i:i + 50]
            params = {"symbols": ",".join(chunk), "timeframe": "1Day", "start": start,
                      "limit": 10000, **extra}
            while True:
                j = self._request("GET", url, params=params) or {}
                for sym, bars in (j.get("bars") or {}).items():
                    out.setdefault(sym, []).extend(bars)
                token = j.get("next_page_token")
                if not token:
                    break
                params["page_token"] = token
        return out

    # ---- trading -----------------------------------------------------------
    def get_asset_class(self, symbol: str) -> Optional[str]:
        try:
            j = self._request("GET", f"{self.trade_url}/v2/assets/{symbol.replace('/', '')}")
            return (j or {}).get("class")
        except AlpacaError:
            return None

    def get_positions(self) -> List[Dict]:
        return self._request("GET", f"{self.trade_url}/v2/positions") or []

    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        params = {"status": "open", "nested": "true", "limit": 500}
        if symbol:
            params["symbols"] = symbol
        orders = self._request("GET", f"{self.trade_url}/v2/orders", params=params) or []
        flat: List[Dict] = []
        for o in orders:
            flat.append(o)
            flat.extend(o.get("legs") or [])
        return [o for o in flat if o.get("status") in OPEN_STATUSES]

    def submit_bracket_order(self, plan: ExitPlan, qty: int, entry_type: str = "market",
                             limit_price: Optional[float] = None,
                             time_in_force: str = "gtc") -> Dict:
        """Entry plus attached ATR stop-loss and take-profit legs.
        Alpaca brackets need whole-share qty and do not support crypto."""
        if "/" in plan.symbol:
            raise AlpacaError("Alpaca does not accept bracket orders for crypto; "
                              "use ExitManager software stops instead")
        if int(qty) != qty or qty <= 0:
            raise AlpacaError("bracket orders need a positive whole-share qty")
        body: Dict[str, Any] = {
            "symbol": plan.symbol, "qty": str(int(qty)),
            "side": "buy" if plan.side == LONG else "sell",
            "type": entry_type, "time_in_force": time_in_force, "order_class": "bracket",
            "take_profit": {"limit_price": f"{plan.take_profit_price}"},
            "stop_loss": {"stop_price": f"{plan.stop_price}"},
        }
        if entry_type == "limit":
            if limit_price is None:
                raise AlpacaError("limit entry needs limit_price")
            body["limit_price"] = f"{limit_price}"
        return self._request("POST", f"{self.trade_url}/v2/orders", json=body)

    def submit_stop_order(self, symbol: str, qty: str, side: str, stop_price: float) -> Dict:
        body = {"symbol": symbol, "qty": str(qty), "side": side, "type": "stop",
                "stop_price": f"{stop_price}", "time_in_force": "gtc"}
        return self._request("POST", f"{self.trade_url}/v2/orders", json=body)

    def replace_stop_price(self, order_id: str, stop_price: float) -> Dict:
        return self._request("PATCH", f"{self.trade_url}/v2/orders/{order_id}",
                             json={"stop_price": f"{stop_price}"})

    def cancel_order(self, order_id: str) -> None:
        self._request("DELETE", f"{self.trade_url}/v2/orders/{order_id}")

    def close_position(self, symbol: str) -> Dict:
        return self._request("DELETE", f"{self.trade_url}/v2/positions/{symbol}")


# ======================================================== ExitManager =====

class ExitManager:
    """Keeps per-position trailing state in a JSON file and syncs stops."""

    def __init__(self, client: AlpacaClient, config: Optional[ExitConfig] = None,
                 state_path: str = "exit_state.json", journal_path: Optional[str] = "bot_journal.json",
                 sector_overrides: Optional[Dict[str, str]] = None, auto_exit: bool = True):
        self.client = client
        self.config = config or ExitConfig()
        self.state_path = state_path
        self.journal_path = journal_path
        self.sector_overrides = {k.upper(): v for k, v in (sector_overrides or {}).items()}
        self.auto_exit = auto_exit
        self.states: Dict[str, TrailState] = self._load_state()
        self.last_prices: Dict[str, float] = {}

    # ---- persistence -------------------------------------------------------
    def _load_state(self) -> Dict[str, TrailState]:
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            return {k: TrailState.from_dict(v) for k, v in raw.items()}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save_state(self) -> None:
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: v.to_dict() for k, v in self.states.items()}, f, indent=2)
        os.replace(tmp, self.state_path)

    def journal(self, event: str, payload: Dict) -> None:
        """Append one record to the journal (a JSON list, or JSON lines if the
        file already holds one record per line)."""
        if not self.journal_path:
            return
        rec = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "event": event, **payload}
        try:
            with open(self.journal_path, "r", encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            text = ""
        stripped = text.strip()
        if stripped.startswith("["):
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError:
                data = None
            if isinstance(data, list):
                data.append(rec)
                tmp = self.journal_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                os.replace(tmp, self.journal_path)
                return
        if not stripped:
            with open(self.journal_path, "w", encoding="utf-8") as f:
                json.dump([rec], f, indent=2)
            return
        with open(self.journal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    # ---- planning ----------------------------------------------------------
    def plan(self, symbol: str, entry_price: Optional[float] = None, side: str = LONG,
             asset_class: Optional[str] = None) -> ExitPlan:
        return self.plan_many({symbol: entry_price}, side, {symbol: asset_class} if asset_class else None)[symbol]

    def plan_many(self, entries: Dict[str, Optional[float]], side: str = LONG,
                  asset_classes: Optional[Dict[str, Optional[str]]] = None) -> Dict[str, ExitPlan]:
        """entries: {symbol: entry price or None to use the last daily close}."""
        asset_classes = asset_classes or {}
        data_syms = {}
        for sym in entries:
            cls = asset_classes.get(sym)
            data_syms[sym] = to_crypto_pair(sym) if (cls == "crypto" or "/" in sym) else sym
        bars = self.client.get_daily_bars(list(set(data_syms.values())),
                                          lookback_bars=max(60, self.config.atr_period * 4))
        plans: Dict[str, ExitPlan] = {}
        for sym, entry in entries.items():
            series = bars.get(data_syms[sym]) or []
            if len(series) < self.config.atr_period + 1:
                raise AlpacaError(f"{sym}: only {len(series)} daily bars from Alpaca; "
                                  f"need {self.config.atr_period + 1}")
            atr, atr_pct, last_close = compute_atr_pct(series, self.config.atr_period)
            cls = asset_classes.get(sym) or ("crypto" if "/" in sym else None)
            plans[sym] = build_exit_plan(sym, entry or last_close, atr_pct, atr, side,
                                         self.config, self.sector_overrides, cls)
        return plans

    def register(self, plan: ExitPlan, note: str = "entry") -> TrailState:
        state = TrailState.from_plan(plan)
        self.states[plan.symbol] = state
        self._save_state()
        self.journal("exit_plan", {"note": note, **plan.to_dict()})
        return state

    def enter_with_bracket(self, symbol: str, qty: int, side: str = LONG,
                           entry_price: Optional[float] = None) -> Tuple[ExitPlan, Dict]:
        """Build the plan, submit the bracket entry, and start trailing it."""
        plan = self.plan(symbol, entry_price, side)
        order = self.client.submit_bracket_order(plan, qty)
        self.register(plan, note=f"bracket order {order.get('id', '')}")
        return plan, order

    # ---- per-loop sync -----------------------------------------------------
    def sync(self, dry_run: bool = False) -> List[Dict]:
        """Call once per bot loop. Returns one action dict per open position."""
        positions = self.client.get_positions()
        open_syms = set()
        actions: List[Dict] = []

        # Adopt positions that have no state yet (opened elsewhere / before
        # this module existed), using Alpaca's average entry price.
        new = {p["symbol"]: p for p in positions if p["symbol"] not in self.states}
        if new:
            by_side: Dict[str, Dict[str, float]] = {}
            classes = {s: p.get("asset_class") for s, p in new.items()}
            for s, p in new.items():
                side = LONG if p.get("side", "long") == "long" else SHORT
                by_side.setdefault(side, {})[s] = float(p["avg_entry_price"])
            for side, entries in by_side.items():
                try:
                    for sym, plan in self.plan_many(entries, side, classes).items():
                        self.register(plan, note="adopted open position")
                except AlpacaError as exc:
                    actions.append({"symbol": ",".join(entries), "action": "error", "detail": str(exc)})

        for p in positions:
            sym = p["symbol"]
            open_syms.add(sym)
            state = self.states.get(sym)
            if state is None:
                continue
            price = float(p.get("current_price") or 0)
            if price <= 0:
                continue
            self.last_prices[sym] = price
            new_state, upd = update_trailing_stop(state, price, self.config)
            actions.append(self._apply(p, state, new_state, upd, price, dry_run))

        # Forget positions that are closed.
        for sym in list(self.states):
            if sym not in open_syms:
                self.journal("position_closed", {"symbol": sym, **self.states[sym].to_dict()})
                del self.states[sym]
        self._save_state()
        return actions

    def _apply(self, pos: Dict, old: TrailState, new: TrailState, upd: StopUpdate,
               price: float, dry_run: bool) -> Dict:
        sym = pos["symbol"]
        is_crypto = pos.get("asset_class") == "crypto"
        exit_side = "sell" if old.side == LONG else "buy"
        result = {"symbol": sym, "price": price, "stop": new.current_stop,
                  "locked": new.locked, "action": "hold", "detail": upd.reason}

        # Crypto has no broker-side bracket: check TP in software too.
        hit_tp = is_crypto and ((price >= new.take_profit_price) if old.side == LONG
                                else (price <= new.take_profit_price))

        if (upd.exit_now or hit_tp) and self.auto_exit:
            result["action"] = "exit"
            result["detail"] = "take profit reached" if hit_tp and not upd.exit_now else upd.reason
            if not dry_run:
                try:
                    for o in self.client.get_open_orders(sym):
                        if o.get("side") == exit_side:
                            self.client.cancel_order(o["id"])
                    self.client.close_position(sym)
                except AlpacaError as exc:
                    result["action"], result["detail"] = "error", str(exc)
            self.states[sym] = new
            self.journal("exit_triggered", {**result, "dry_run": dry_run})
            return result

        if not upd.changed:
            self.states[sym] = new
            return result

        if is_crypto:
            # Software stop: the new level is tracked here and enforced above.
            self.states[sym] = new
            result["action"] = "stop_moved_software"
            self.journal("stop_moved", {**result, "from": old.current_stop})
            return result

        result["action"] = "stop_moved"
        if dry_run:
            self.states[sym] = new
            result["detail"] += " (dry run)"
            return result
        try:
            sells = [o for o in self.client.get_open_orders(sym) if o.get("side") == exit_side]
            stops = [o for o in sells if o.get("type") in ("stop", "stop_limit", "trailing_stop")]
            if stops:
                self.client.replace_stop_price(stops[0]["id"], upd.new_stop)
            elif not sells:
                self.client.submit_stop_order(sym, str(abs(float(pos["qty"]))), exit_side, upd.new_stop)
                result["detail"] += " (new stop order)"
            else:
                # A non-stop exit order already holds the shares; adding a stop
                # would be a second sell order, which Alpaca paper rejects.
                result["action"] = "conflict"
                result["detail"] = "another exit order holds the position; stop not placed"
                self.states[sym] = old
                self.journal("stop_conflict", result)
                return result
        except AlpacaError as exc:
            result["action"], result["detail"] = "error", str(exc)
            self.states[sym] = old       # retry next loop
            return result
        self.states[sym] = new
        self.journal("stop_moved", {**result, "from": old.current_stop})
        return result
