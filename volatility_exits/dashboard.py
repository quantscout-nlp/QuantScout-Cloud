"""Dashboard output: per-position SL / TP / ATR% / trailing status.

* dashboard_rows()        -> list of dicts (JSON-ready; works with Streamlit's
                             st.dataframe or any web front end).
* render_html_table()     -> a self-contained HTML page. No JavaScript, so
                             Flask/Jinja cannot mangle template literals.
* make_flask_blueprint()  -> optional Flask routes /exits and /exits.json.
"""

import html
from typing import Callable, Dict, Iterable, List, Mapping, Optional

from .core import LONG, TrailState


def dashboard_rows(states: Iterable[TrailState],
                   prices: Optional[Mapping[str, float]] = None) -> List[Dict]:
    prices = prices or {}
    rows = []
    for s in states:
        price = prices.get(s.symbol)
        sign = 1 if s.side == LONG else -1
        row = {
            "symbol": s.symbol,
            "side": s.side,
            "sector": s.sector,
            "atr_pct": round(s.atr_pct, 2),
            "entry": s.entry_price,
            "price": price,
            "stop": s.current_stop,
            "initial_stop": s.initial_stop,
            "take_profit": s.take_profit_price,
            "sl_pct": round(abs(s.entry_price - s.initial_stop) / s.entry_price * 100, 2),
            "tp_pct": round(abs(s.take_profit_price - s.entry_price) / s.entry_price * 100, 2),
            "trail_pct": round(s.trail_pct, 2),
            "lock_trigger": s.lock_trigger_price,
            "status": "LOCKED / TRAILING" if s.locked else "INITIAL STOP",
            "pnl_pct": None,
            "to_stop_pct": None,
        }
        if price:
            row["pnl_pct"] = round(sign * (price - s.entry_price) / s.entry_price * 100, 2)
            row["to_stop_pct"] = round(sign * (price - s.current_stop) / price * 100, 2)
        rows.append(row)
    return rows


_COLUMNS = [
    ("symbol", "Symbol"), ("sector", "Sector"), ("atr_pct", "ATR %"),
    ("entry", "Entry"), ("price", "Price"), ("pnl_pct", "P&L %"),
    ("stop", "Stop"), ("sl_pct", "SL %"), ("take_profit", "Take Profit"),
    ("tp_pct", "TP %"), ("trail_pct", "Trail %"), ("lock_trigger", "Lock at"),
    ("to_stop_pct", "To Stop %"), ("status", "Status"),
]


def _fmt(key: str, v) -> str:
    if v is None:
        return "-"
    if key.endswith("_pct") and isinstance(v, (int, float)):
        return f"{v:.2f}%"
    if isinstance(v, float):
        return f"{v:,.4f}" if abs(v) < 1 else f"{v:,.2f}"
    return html.escape(str(v))


def render_html_table(rows: List[Dict], title: str = "Volatility Exits",
                      refresh_seconds: int = 30) -> str:
    head = "".join(f"<th>{label}</th>" for _, label in _COLUMNS)
    body = []
    for r in rows:
        cls = "locked" if r.get("status", "").startswith("LOCKED") else ""
        pnl = r.get("pnl_pct")
        pnl_cls = "pos" if pnl and pnl > 0 else "neg" if pnl and pnl < 0 else ""
        cells = []
        for key, _ in _COLUMNS:
            c = pnl_cls if key == "pnl_pct" else ""
            cells.append(f'<td class="{c}">{_fmt(key, r.get(key))}</td>')
        body.append(f'<tr class="{cls}">{"".join(cells)}</tr>')
    if not body:
        body.append(f'<tr><td colspan="{len(_COLUMNS)}">No open positions</td></tr>')
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta http-equiv="refresh" content="{int(refresh_seconds)}">
<title>{html.escape(title)}</title>
<style>
body{{font-family:system-ui,Segoe UI,Arial,sans-serif;background:#0f1419;color:#e6e6e6;margin:20px}}
table{{border-collapse:collapse;width:100%;font-size:14px}}
th,td{{padding:6px 10px;border-bottom:1px solid #2a3139;text-align:right;white-space:nowrap}}
th:nth-child(-n+2),td:nth-child(-n+2){{text-align:left}}
th{{background:#1b232c;color:#9fb3c8}}
tr.locked td:last-child{{color:#4cd964;font-weight:600}}
td.pos{{color:#4cd964}} td.neg{{color:#ff5c5c}}
</style></head><body>
<h2>{html.escape(title)}</h2>
<table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>
</body></html>"""


def make_flask_blueprint(get_rows: Callable[[], List[Dict]], url_prefix: str = ""):
    """Flask routes: GET /exits (HTML) and GET /exits.json.

    get_rows is called on every request, e.g.
        lambda: dashboard_rows(manager.states.values(), manager.last_prices)
    """
    from flask import Blueprint, Response, jsonify  # imported only when used

    bp = Blueprint("volatility_exits", __name__, url_prefix=url_prefix)

    @bp.route("/exits")
    def exits_html():
        return Response(render_html_table(get_rows()), mimetype="text/html")

    @bp.route("/exits.json")
    def exits_json():
        return jsonify(get_rows())

    return bp
