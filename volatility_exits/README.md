# volatility_exits

Sector-aware, volatility-scaled exits for any Python trading bot. Each ticker's
stop-loss (SL) and take-profit (TP) come from its own ATR% and its sector, so a
volatile name like LEU gets wide exits and a stable name like COST gets tight
ones. Nothing here is tied to one bot. The math in `core.py` has no
dependencies. The Alpaca adapter only needs `requests`.

## How the levels are set

1. **ATR%**: Wilder ATR(14) on daily bars from Alpaca, divided by the last close.
2. **Sector**: picked from your overrides, then Alpaca's asset class (crypto),
   then the built-in map in `sectors.py`. Alpaca does not report sectors, so
   an unmapped ticker is placed in a volatility tier based on its own ATR%.
3. **SL% = k_sl × ATR%** and **TP% = k_tp × ATR%**, using the sector multipliers.
4. **Clamps**: SL stays between 0.75% and 12%, TP between 1% and 20%.
5. **Reward/risk**: TP is raised to at least 1.5 × SL. If the TP cap prevents
   that, SL is tightened instead.

| Sector            | SL multiplier | TP multiplier |
|-------------------|---------------|---------------|
| Consumer Staples  | 1.0 × ATR%    | 1.5 × ATR%    |
| Tech              | 1.5 × ATR%    | 2.5 × ATR%    |
| Energy            | 1.5 × ATR%    | 2.5 × ATR%    |
| Mining            | 2.0 × ATR%    | 3.0 × ATR%    |
| Biotech           | 2.0 × ATR%    | 3.5 × ATR%    |
| Crypto            | 2.5 × ATR%    | 4.0 × ATR%    |

The approved sectors are listed above. `config.py` also has profiles for
Utilities, Index ETF, Financials, Healthcare, Industrials, Real Estate,
Consumer Discretionary and Communication. It also defines the four
volatility tiers used for unmapped tickers.

Example with entry at $100: LEU (Energy, ATR 5.5%) gets SL −8.25% and TP +13.75%.
COST (Consumer Staples, ATR 1.3%) gets SL −1.3% and TP +1.95%.

## Trailing stop with 0.5% momentum lock

* **Before the lock**, the initial ATR stop stays fixed. This lets the trade
  ride out normal noise.
* **The lock arms** when price moves 1R in your favor, meaning the gain equals
  the initial SL distance. The stop then jumps to **entry +0.5%**, so the
  trade can no longer turn into a loss.
* **After the lock**, the stop trails the best price by the sector trail
  distance (default: the same as the SL distance). It only moves in your
  favor and never loosens.
* The stop order is updated only when the stop improves by at least 0.10%.
  This avoids flooding the broker with tiny changes.

Every number above is a field in `ExitConfig` (`lock_profit_pct`,
`lock_trigger_r`, `min_stop_step_pct`, and so on).

## Use it in a bot

```python
from volatility_exits.alpaca_adapter import AlpacaClient, ExitManager

client = AlpacaClient.from_env(paper=True)          # reads ALPACA_API_KEY / ALPACA_SECRET_KEY etc.
exits = ExitManager(client, state_path="exit_state.json", journal_path="bot_journal.json")

# Entry: bracket order with ATR-based SL/TP (whole shares only)
plan, order = exits.enter_with_bracket("LEU", qty=10)

# Every bot loop: trail stops, arm momentum locks, exit when needed
for action in exits.sync():
    print(action)
```

`sync()` also adopts positions that were opened elsewhere, using Alpaca's
average entry price. It updates the existing stop leg in place and does not
add a second sell order, because Alpaca paper accounts allow only one sell
order per position. If a position has no exit order at all, `sync()` places
a single stop order for it. Alpaca has no bracket orders for crypto, so crypto
stops and targets are enforced in software on each `sync()`.

Use the math without Alpaca:

```python
from volatility_exits import build_exit_plan_from_bars, TrailState, update_trailing_stop
plan = build_exit_plan_from_bars("COST", entry_price=905.0, bars=my_daily_bars)
state = TrailState.from_plan(plan)
state, update = update_trailing_stop(state, last_price)
```

## Dashboard

```python
from volatility_exits import dashboard_rows, make_flask_blueprint
app.register_blueprint(make_flask_blueprint(
    lambda: dashboard_rows(exits.states.values(), exits.last_prices)))
# -> /exits (HTML table, no JavaScript) and /exits.json
```

The table shows, for each position: sector, ATR%, entry, price, P&L%, current
stop, SL%, TP, TP%, trail%, lock price, distance to stop, and lock status.
For Streamlit, call `st.dataframe(dashboard_rows(...))`.

## Command line

```
python -m volatility_exits LEU COST NVDA            # plan table, entry = last close
python -m volatility_exits LEU=42.10 --json         # explicit entry, JSON output
python -m volatility_exits --sync --dry-run --html exits.html
python -m volatility_exits --sync                   # one real pass on the paper account
```

## Tests

```
python -m unittest discover tests
```
