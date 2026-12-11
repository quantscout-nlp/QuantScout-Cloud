"""
Simulated dry run of the SMA 9/20 signal run, saved to PostgreSQL.

  DATABASE_URL=postgresql://user:pass@host:5432/dbname python simulate_dry_run.py
  python simulate_dry_run.py --print-only        # no database, just print

Uses SYNTHETIC, seeded random-walk bars (NOT market data) and the real engine
(sma920_engine.decide), so the same seed always gives the same decisions.
Nothing is sent to Alpaca. Rows are saved with source='SIMULATED' so they can
never be mistaken for real dry-run or paper-trading data.
"""
import argparse
import random
import sys
from datetime import date, timedelta

import pandas as pd

import sma920_engine as engine

N_BARS = 60
SEED = 920


def last_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def synthetic_bars(ticker: str, end: date, seed: int) -> pd.DataFrame:
    rng = random.Random(f"{seed}:{ticker}")
    price = rng.uniform(8, 300)
    drift = rng.uniform(-0.002, 0.002)
    base_vol = rng.uniform(2e5, 5e7)
    days = pd.bdate_range(end=end, periods=N_BARS)
    rows = []
    for d in days:
        o = price
        price = max(1.0, price * (1 + drift + rng.gauss(0, 0.02)))
        hi = max(o, price) * (1 + abs(rng.gauss(0, 0.006)))
        lo = min(o, price) * (1 - abs(rng.gauss(0, 0.006)))
        rows.append((d.date(), round(o, 2), round(hi, 2), round(lo, 2), round(price, 2),
                     int(base_vol * rng.uniform(0.6, 1.4))))
    return pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"]).set_index("date")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="signal date T (YYYY-MM-DD); default last weekday")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--print-only", action="store_true", help="do not touch any database")
    args = ap.parse_args()

    t = date.fromisoformat(args.date) if args.date else last_weekday(date.today() - timedelta(days=1))
    watch = engine.WATCHLIST
    bars = {s: synthetic_bars(s, t, args.seed) for s in watch}

    rng = random.Random(args.seed)
    held = set(rng.sample(watch, 5))          # five pretend open positions
    decisions = engine.decide(bars, held, buying_power=50_000.0, exit_eligible=held)

    rows = []
    for d in decisions:
        row = dict(d)
        if d["action"] == engine.BUY:
            row["order_id"] = engine.client_order_id(d["ticker"], d["signal_date"], engine.BUY)
            row["status"] = "SIMULATED: not submitted"
        elif d["action"] == engine.SELL:
            row["order_id"] = engine.client_order_id(d["ticker"], d["signal_date"], engine.SELL)
            row["status"] = "SIMULATED: not submitted"
        rows.append(row)

    summary = {a: sum(1 for r in rows if r["action"] == a) for a in ("BUY", "SELL", "HOLD", "SKIP")}
    print(f"SIMULATED signal run | T = {t} | seed {args.seed} | {len(watch)} symbols | held {sorted(held)}")
    print("Decisions:", summary)
    for r in rows:
        if r["action"] in ("BUY", "SELL"):
            print(f"  {r['action']:<4} {r['ticker']:<6} shares={r['shares']} close={r['close']:.2f} "
                  f"adv20=${r['adv20']:,.0f} | {r['reason']}")

    if args.print_only:
        return 0
    try:
        import sma920_db
        with sma920_db.connect() as conn:
            run_id = sma920_db.save_run(
                conn, run_kind="signal", source="SIMULATED", signal_date=t.isoformat(), dry_run=True,
                watchlist_size=len(watch), rows=rows,
                note=f"synthetic bars, seed {args.seed}; not market data")
        print(f"Saved to PostgreSQL: sma920_runs.run_id = {run_id} ({len(rows)} decision rows)")
    except Exception as exc:   # never leave a half-reported result
        print(f"DATABASE SAVE FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
