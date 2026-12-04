"""Volatility exits: sector-aware, ATR%-based stop-loss / take-profit with a
trailing stop and momentum lock. Bot-agnostic; see volatility_exits/README.md.
"""

from .config import (DEFAULT_SECTOR_PROFILES, DEFAULT_VOLATILITY_TIERS, ExitConfig,
                     SectorProfile)
from .core import (LONG, SHORT, ExitPlan, StopUpdate, TrailState, build_exit_plan,
                   build_exit_plan_from_bars, compute_atr, compute_atr_pct, round_price,
                   update_trailing_stop)
from .dashboard import dashboard_rows, make_flask_blueprint, render_html_table
from .sectors import BUILTIN_SECTOR_MAP, resolve_sector

__all__ = [
    "ExitConfig", "SectorProfile", "DEFAULT_SECTOR_PROFILES", "DEFAULT_VOLATILITY_TIERS",
    "LONG", "SHORT", "ExitPlan", "StopUpdate", "TrailState",
    "build_exit_plan", "build_exit_plan_from_bars", "compute_atr", "compute_atr_pct",
    "round_price", "update_trailing_stop",
    "dashboard_rows", "render_html_table", "make_flask_blueprint",
    "BUILTIN_SECTOR_MAP", "resolve_sector",
]
# The Alpaca adapter (needs `requests`) is imported explicitly:
#   from volatility_exits.alpaca_adapter import AlpacaClient, ExitManager
