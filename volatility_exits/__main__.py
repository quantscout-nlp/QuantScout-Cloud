"""Command line.

  Plan exits for tickers (entry = last daily close unless given):
      python -m volatility_exits LEU COST NVDA
      python -m volatility_exits LEU=42.10 COST --side long --json

  One trailing-stop pass over open Alpaca paper positions:
      python -m volatility_exits --sync --dry-run
      python -m volatility_exits --sync

  Write the dashboard HTML after a sync:
      python -m volatility_exits --sync --dry-run --html exits.html

Keys come from environment variables (see AlpacaClient.from_env).
"""

import argparse
import json
import sys

from .alpaca_adapter import AlpacaClient, AlpacaError, ExitManager
from .dashboard import dashboard_rows, render_html_table


def _print_plans(plans) -> None:
    hdr = f"{'Symbol':<9}{'Sector':<20}{'ATR%':>7}{'Entry':>11}{'SL%':>7}{'Stop':>11}{'TP%':>7}{'Target':>11}{'R':>6}{'Trail%':>8}{'Lock@':>11}"
    print(hdr)
    print("-" * len(hdr))
    for p in plans.values():
        print(f"{p.symbol:<9}{p.sector[:19]:<20}{p.atr_pct:>7.2f}{p.entry_price:>11.2f}"
              f"{p.sl_pct:>7.2f}{p.stop_price:>11.2f}{p.tp_pct:>7.2f}{p.take_profit_price:>11.2f}"
              f"{p.reward_risk:>6.2f}{p.trail_pct:>8.2f}{p.lock_trigger_price:>11.2f}")
        for note in p.adjustments:
            print(f"{'':<9}note: {note}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="volatility_exits", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickers", nargs="*", help="SYMBOL or SYMBOL=ENTRY_PRICE")
    ap.add_argument("--side", choices=["long", "short"], default="long")
    ap.add_argument("--json", action="store_true", help="print plans as JSON")
    ap.add_argument("--sync", action="store_true", help="run one trailing-stop pass")
    ap.add_argument("--dry-run", action="store_true", help="with --sync: change no orders")
    ap.add_argument("--live", action="store_true", help="use the live account (default paper)")
    ap.add_argument("--state", default="exit_state.json")
    ap.add_argument("--journal", default="bot_journal.json")
    ap.add_argument("--html", help="with --sync: write dashboard HTML to this file")
    args = ap.parse_args(argv)

    if not args.tickers and not args.sync:
        ap.print_help()
        return 2
    try:
        client = AlpacaClient.from_env(paper=not args.live)
        mgr = ExitManager(client, state_path=args.state,
                          journal_path=None if args.dry_run else args.journal)
        if args.tickers:
            entries = {}
            for t in args.tickers:
                sym, _, px = t.partition("=")
                entries[sym.upper()] = float(px) if px else None
            plans = mgr.plan_many(entries, side=args.side)
            if args.json:
                print(json.dumps({k: v.to_dict() for k, v in plans.items()}, indent=2))
            else:
                _print_plans(plans)
        if args.sync:
            for a in mgr.sync(dry_run=args.dry_run):
                print(json.dumps(a))
            if args.html:
                rows = dashboard_rows(mgr.states.values(), mgr.last_prices)
                with open(args.html, "w", encoding="utf-8") as f:
                    f.write(render_html_table(rows))
                print(f"dashboard written to {args.html}")
    except (AlpacaError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
