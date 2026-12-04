"""Tunable settings for the volatility exit engine.

Every number here is a default. Pass your own ExitConfig to any function to
override. Nothing in this package depends on a specific bot.

Approved defaults (Dec 2026 review):
  * ATR on daily bars, period 14, Wilder smoothing.
  * SL = k_sl[sector] x ATR%,  TP = k_tp[sector] x ATR%.
  * ATR fully replaces the old fixed 1% / 2% exits.
  * Clamps: SL 0.75%-12%, TP 1.0%-20%. TP must be >= 1.5 x SL.
  * Trailing stop with a 0.5% momentum lock.
"""

from dataclasses import dataclass, field
from typing import Dict, Tuple


@dataclass(frozen=True)
class SectorProfile:
    """Multipliers applied to ATR% for one sector."""
    k_sl: float           # stop-loss distance   = k_sl  x ATR%
    k_tp: float           # take-profit distance = k_tp  x ATR%
    k_trail: float = 0.0  # trailing distance    = k_trail x ATR% (0 = use k_sl)

    def trail_multiplier(self) -> float:
        return self.k_trail if self.k_trail > 0 else self.k_sl


# Approved six sectors, plus extra sectors marked "added" so a watchlist that
# holds banks, utilities or ETFs still gets a sensible profile.
DEFAULT_SECTOR_PROFILES: Dict[str, SectorProfile] = {
    # --- approved ---
    "Consumer Staples":       SectorProfile(k_sl=1.0,  k_tp=1.5),
    "Tech":                   SectorProfile(k_sl=1.5,  k_tp=2.5),
    "Energy":                 SectorProfile(k_sl=1.5,  k_tp=2.5),
    "Mining":                 SectorProfile(k_sl=2.0,  k_tp=3.0),
    "Biotech":                SectorProfile(k_sl=2.0,  k_tp=3.5),
    "Crypto":                 SectorProfile(k_sl=2.5,  k_tp=4.0),
    # --- added (not in the approved table; adjust freely) ---
    "Utilities":              SectorProfile(k_sl=1.0,  k_tp=1.5),
    "Index ETF":              SectorProfile(k_sl=1.0,  k_tp=1.5),
    "Financials":             SectorProfile(k_sl=1.25, k_tp=2.0),
    "Healthcare":             SectorProfile(k_sl=1.25, k_tp=2.0),
    "Industrials":            SectorProfile(k_sl=1.25, k_tp=2.0),
    "Real Estate":            SectorProfile(k_sl=1.25, k_tp=2.0),
    "Consumer Discretionary": SectorProfile(k_sl=1.5,  k_tp=2.5),
    "Communication":          SectorProfile(k_sl=1.5,  k_tp=2.5),
}

# Used when a ticker's sector is unknown: the ticker is classified by its own
# measured ATR%. Each entry is (upper ATR% bound, tier name, profile).
DEFAULT_VOLATILITY_TIERS: Tuple[Tuple[float, str, SectorProfile], ...] = (
    (2.0,          "Low-Vol Tier",     SectorProfile(k_sl=1.0, k_tp=1.5)),
    (4.0,          "Medium-Vol Tier",  SectorProfile(k_sl=1.5, k_tp=2.5)),
    (7.0,          "High-Vol Tier",    SectorProfile(k_sl=2.0, k_tp=3.0)),
    (float("inf"), "Extreme-Vol Tier", SectorProfile(k_sl=2.5, k_tp=4.0)),
)


@dataclass(frozen=True)
class ExitConfig:
    # ATR
    atr_period: int = 14
    atr_timeframe: str = "1Day"

    # Clamps, in percent of entry price
    sl_min_pct: float = 0.75
    sl_max_pct: float = 12.0
    tp_min_pct: float = 1.0
    tp_max_pct: float = 20.0

    # Minimum reward/risk: TP% >= min_reward_risk x SL%
    min_reward_risk: float = 1.5

    # Trailing stop with momentum lock
    trailing_enabled: bool = True
    lock_profit_pct: float = 0.5    # stop floor once locked: entry +0.5%
    lock_trigger_r: float = 1.0     # lock arms when gain >= 1.0 x initial SL%
    min_stop_step_pct: float = 0.10  # skip broker updates smaller than this

    sector_profiles: Dict[str, SectorProfile] = field(
        default_factory=lambda: dict(DEFAULT_SECTOR_PROFILES))
    volatility_tiers: Tuple[Tuple[float, str, SectorProfile], ...] = DEFAULT_VOLATILITY_TIERS
