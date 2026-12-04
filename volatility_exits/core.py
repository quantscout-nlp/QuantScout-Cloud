"""Pure exit math: ATR, ATR%, sector-scaled SL/TP, trailing stop with momentum lock.

No network calls and no third-party imports, so it runs in any bot, backtest
or notebook. Bars are plain dicts with high/low/close under either Alpaca's
short keys (h, l, c) or long keys (high, low, close).
"""

import math
from dataclasses import asdict, dataclass, field, replace
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

from .config import ExitConfig
from .sectors import resolve_sector

LONG = "long"
SHORT = "short"


# ---------------------------------------------------------------- ATR -----

def _bar_hlc(bar: Mapping) -> Tuple[float, float, float]:
    try:
        h = bar["h"] if "h" in bar else bar["high"]
        l = bar["l"] if "l" in bar else bar["low"]
        c = bar["c"] if "c" in bar else bar["close"]
    except KeyError as exc:
        raise ValueError(f"bar is missing high/low/close: {bar!r}") from exc
    return float(h), float(l), float(c)


def compute_atr(bars: Iterable[Mapping], period: int = 14) -> float:
    """Wilder's Average True Range over oldest-to-newest bars.

    Needs at least period + 1 bars (one prior close for the first true range).
    """
    hlc = [_bar_hlc(b) for b in bars]
    if period < 1:
        raise ValueError("ATR period must be >= 1")
    if len(hlc) < period + 1:
        raise ValueError(f"need at least {period + 1} bars for ATR({period}), got {len(hlc)}")

    trs: List[float] = []
    for i in range(1, len(hlc)):
        h, l, _ = hlc[i]
        prev_close = hlc[i - 1][2]
        trs.append(max(h - l, abs(h - prev_close), abs(l - prev_close)))

    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def compute_atr_pct(bars: Iterable[Mapping], period: int = 14) -> Tuple[float, float, float]:
    """Return (atr, atr_pct, last_close). atr_pct = ATR / last close x 100."""
    bars = list(bars)
    atr = compute_atr(bars, period)
    last_close = _bar_hlc(bars[-1])[2]
    if last_close <= 0:
        raise ValueError("last close must be positive")
    return atr, atr / last_close * 100.0, last_close


# ------------------------------------------------------------ pricing -----

def price_decimals(price: float) -> int:
    """US equity tick rule: $1 and up trades in cents, sub-$1 in 1/100 cent."""
    return 2 if price >= 1.0 else 4


def round_price(price: float, direction: str = "nearest") -> float:
    """Round to a valid tick. direction: nearest, down or up."""
    d = price_decimals(price)
    factor = 10 ** d
    if direction == "down":
        return math.floor(price * factor + 1e-9) / factor
    if direction == "up":
        return math.ceil(price * factor - 1e-9) / factor
    return round(price, d)


# ----------------------------------------------------------- exit plan -----

@dataclass
class ExitPlan:
    symbol: str
    side: str
    entry_price: float
    atr: float
    atr_pct: float
    sector: str
    sector_source: str
    k_sl: float
    k_tp: float
    sl_pct: float
    tp_pct: float
    trail_pct: float
    stop_price: float
    take_profit_price: float
    lock_trigger_pct: float
    lock_trigger_price: float
    lock_floor_price: float
    reward_risk: float
    adjustments: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict:
        return asdict(self)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def build_exit_plan(
    symbol: str,
    entry_price: float,
    atr_pct: float,
    atr: Optional[float] = None,
    side: str = LONG,
    config: Optional[ExitConfig] = None,
    sector_overrides: Optional[Dict[str, str]] = None,
    asset_class: Optional[str] = None,
) -> ExitPlan:
    """Turn a ticker's ATR% into concrete SL / TP / trailing levels."""
    cfg = config or ExitConfig()
    if entry_price <= 0:
        raise ValueError("entry_price must be positive")
    if atr_pct <= 0:
        raise ValueError("atr_pct must be positive")
    side = side.lower()
    if side not in (LONG, SHORT):
        raise ValueError("side must be 'long' or 'short'")

    sector, profile, source = resolve_sector(symbol, atr_pct, cfg, sector_overrides, asset_class)
    notes: List[str] = []

    raw_sl = profile.k_sl * atr_pct
    raw_tp = profile.k_tp * atr_pct

    sl_pct = _clamp(raw_sl, cfg.sl_min_pct, cfg.sl_max_pct)
    if sl_pct != raw_sl:
        notes.append(f"SL clamped {raw_sl:.2f}% -> {sl_pct:.2f}%")

    tp_pct = max(raw_tp, cfg.min_reward_risk * sl_pct)
    if tp_pct != raw_tp:
        notes.append(f"TP raised {raw_tp:.2f}% -> {tp_pct:.2f}% for {cfg.min_reward_risk}R")
    clamped_tp = _clamp(tp_pct, cfg.tp_min_pct, cfg.tp_max_pct)
    if clamped_tp != tp_pct:
        notes.append(f"TP clamped {tp_pct:.2f}% -> {clamped_tp:.2f}%")
        tp_pct = clamped_tp
    if tp_pct < cfg.min_reward_risk * sl_pct:
        # TP ceiling bit; tighten SL so reward/risk still holds.
        new_sl = tp_pct / cfg.min_reward_risk
        notes.append(f"SL tightened {sl_pct:.2f}% -> {new_sl:.2f}% to keep {cfg.min_reward_risk}R")
        sl_pct = new_sl

    trail_pct = _clamp(profile.trail_multiplier() * atr_pct, cfg.sl_min_pct, cfg.sl_max_pct)
    lock_trigger_pct = max(cfg.lock_trigger_r * sl_pct, cfg.lock_profit_pct)

    if side == LONG:
        stop = round_price(entry_price * (1 - sl_pct / 100), "down")
        tp = round_price(entry_price * (1 + tp_pct / 100), "up")
        lock_trigger_price = round_price(entry_price * (1 + lock_trigger_pct / 100), "up")
        lock_floor = round_price(entry_price * (1 + cfg.lock_profit_pct / 100), "up")
    else:
        stop = round_price(entry_price * (1 + sl_pct / 100), "up")
        tp = round_price(entry_price * (1 - tp_pct / 100), "down")
        lock_trigger_price = round_price(entry_price * (1 - lock_trigger_pct / 100), "down")
        lock_floor = round_price(entry_price * (1 - cfg.lock_profit_pct / 100), "down")

    return ExitPlan(
        symbol=symbol.upper(),
        side=side,
        entry_price=entry_price,
        atr=atr if atr is not None else entry_price * atr_pct / 100,
        atr_pct=round(atr_pct, 4),
        sector=sector,
        sector_source=source,
        k_sl=profile.k_sl,
        k_tp=profile.k_tp,
        sl_pct=round(sl_pct, 4),
        tp_pct=round(tp_pct, 4),
        trail_pct=round(trail_pct, 4),
        stop_price=stop,
        take_profit_price=tp,
        lock_trigger_pct=round(lock_trigger_pct, 4),
        lock_trigger_price=lock_trigger_price,
        lock_floor_price=lock_floor,
        reward_risk=round(tp_pct / sl_pct, 3),
        adjustments=notes,
    )


def build_exit_plan_from_bars(
    symbol: str,
    entry_price: float,
    bars: Iterable[Mapping],
    side: str = LONG,
    config: Optional[ExitConfig] = None,
    sector_overrides: Optional[Dict[str, str]] = None,
    asset_class: Optional[str] = None,
) -> ExitPlan:
    cfg = config or ExitConfig()
    atr, atr_pct, _ = compute_atr_pct(bars, cfg.atr_period)
    return build_exit_plan(symbol, entry_price, atr_pct, atr, side, cfg, sector_overrides, asset_class)


# ------------------------------------------------- trailing / momentum lock -

@dataclass
class TrailState:
    """Per-position state the trailing logic needs between bot loops."""
    symbol: str
    side: str
    entry_price: float
    initial_stop: float
    current_stop: float
    take_profit_price: float
    trail_pct: float
    lock_trigger_price: float
    lock_floor_price: float
    extreme_price: float          # highest high (long) / lowest low (short)
    locked: bool = False
    sector: str = ""
    atr_pct: float = 0.0

    @classmethod
    def from_plan(cls, plan: ExitPlan) -> "TrailState":
        return cls(
            symbol=plan.symbol, side=plan.side, entry_price=plan.entry_price,
            initial_stop=plan.stop_price, current_stop=plan.stop_price,
            take_profit_price=plan.take_profit_price, trail_pct=plan.trail_pct,
            lock_trigger_price=plan.lock_trigger_price,
            lock_floor_price=plan.lock_floor_price,
            extreme_price=plan.entry_price, sector=plan.sector, atr_pct=plan.atr_pct,
        )

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping) -> "TrailState":
        names = cls.__dataclass_fields__.keys()
        return cls(**{k: d[k] for k in names if k in d})


@dataclass
class StopUpdate:
    changed: bool           # True -> move the broker stop to new_stop
    new_stop: float
    exit_now: bool          # True -> price already through the stop; close it
    reason: str


def update_trailing_stop(
    state: TrailState, last_price: float, config: Optional[ExitConfig] = None,
) -> Tuple[TrailState, StopUpdate]:
    """Advance the trailing stop for one new price. Never loosens the stop.

    Before the lock arms, the initial ATR stop stays put so the trade has room.
    Once price reaches lock_trigger_price, the stop jumps to at least the
    lock floor (entry +0.5% for longs) and then trails the best price by
    trail_pct. The stop only ratchets in the trade's favour.
    """
    cfg = config or ExitConfig()
    long = state.side == LONG
    s = replace(state)

    if long:
        s.extreme_price = max(s.extreme_price, last_price)
        hit_stop = last_price <= s.current_stop
    else:
        s.extreme_price = min(s.extreme_price, last_price)
        hit_stop = last_price >= s.current_stop
    if hit_stop:
        return s, StopUpdate(False, s.current_stop, True, "price at or through stop")

    if not cfg.trailing_enabled:
        return s, StopUpdate(False, s.current_stop, False, "trailing disabled")

    just_locked = False
    if not s.locked:
        reached = (s.extreme_price >= s.lock_trigger_price) if long else (s.extreme_price <= s.lock_trigger_price)
        if reached:
            s.locked = just_locked = True
    if not s.locked:
        return s, StopUpdate(False, s.current_stop, False, "waiting for momentum lock")

    if long:
        trail = round_price(s.extreme_price * (1 - s.trail_pct / 100), "down")
        candidate = max(s.current_stop, s.lock_floor_price, trail)
        improvement = candidate - s.current_stop
        through = candidate >= last_price
    else:
        trail = round_price(s.extreme_price * (1 + s.trail_pct / 100), "up")
        candidate = min(s.current_stop, s.lock_floor_price, trail)
        improvement = s.current_stop - candidate
        through = candidate <= last_price

    min_step = last_price * cfg.min_stop_step_pct / 100
    if improvement <= 0 or (improvement < min_step and not just_locked):
        return s, StopUpdate(False, s.current_stop, False, "locked; no meaningful improvement")

    s.current_stop = candidate
    if through:
        # A pullback already sits beyond the new stop: a stop order would be
        # rejected, so tell the caller to exit instead.
        return s, StopUpdate(True, candidate, True, "locked stop is at/through price; exit")
    reason = "momentum lock armed" if just_locked else "trailing stop raised" if long else "trailing stop lowered"
    return s, StopUpdate(True, candidate, False, reason)
