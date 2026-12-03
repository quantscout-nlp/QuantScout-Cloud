# HANDOFF: SMA 9/20 bot, remaining steps (run on your Windows machine)

Paste this whole file into Claude Desktop (Claude Code, local) with the repo open. Do the steps in order and stop at the first failure.

## Context
- Repo: `quantscout-nlp/QuantScout-Cloud`, branch `claude/kind-euler-4gaeit` (draft PR #7). Work in `sma920/`.
- Strategy: daily SMA9/SMA20 bullish cross, buy next open, exit on bearish cross, 2xATR14 stop, $1,500 per trade. Rules live in `sma920_engine.py`. Do not change strategy logic.
- Alpaca PAPER only. Keep `DRY_RUN = True` in `sma920_bot.py` until step 5.

## Steps (tests count becomes higher once the new rules have tests)
1. **Setup.** `git pull`, then `pip install -r sma920/requirements.txt`. Confirm `.env` has `ALPACA_PAPER_API_KEY` and `ALPACA_PAPER_SECRET_KEY` (paper keys only, never the live ones).
2. **Tests.** In `sma920/`: `python -m pytest -q`. Expect 19 passed.
3. **Watchlist = my 147-symbol list.** It lives in my local bot `F:\Claude API AI Trading Bot\alpaca_momentum_bot.py` (the watchlist variable), not in this repo. Copy those 147 symbols to `sma920/raw_symbols.txt`, then run `python build_watchlist.py raw_symbols.txt`. Report parsed/kept/dropped counts (expect about 147; list any dropped). Commit `universal_watchlist.txt` (not `raw_symbols.txt`).
   - Later option: my 2,825-symbol universe (market cap over $500M, price over $5, no ETFs, built from massive.com S3 flat files, relayed through Railway). Use it only after steps 4 and 5 below, and only if I ask.
4. **Dry run.** After 4:30 PM ET on a trading day: `python sma920_bot.py signal`. Check `sma920_journal.csv` against 3 tickers by hand (SMA9/SMA20 on T and T-1). Run it a second time and confirm no duplicate orders. Report the "Evaluated X of Y tickers" line; X should be close to Y.
5. **Go live on paper (ask me first).** Set `DRY_RUN = False`. Schedule in Windows Task Scheduler, in my local time converted from ET: `python sma920_bot.py signal` at 8:00 PM ET, and `python sma920_bot.py stop` at 9:35 AM ET, both on trading days.
6. **QuantConnect backtest.** In a QC cloud project upload `quantconnect/main.py`, `sma920_engine.py` and `universal_watchlist.txt` (unchanged). Run with project parameter `version=A`, then `version=B`, then `A` again. If 2,800+ symbols is too slow or exceeds my QC tier, run on the first 500 symbols and report that. Compare total return, CAGR, max drawdown, Sharpe, win rate, avg win/loss, trades. The two `A` runs must show the same `Fill Fingerprint`.
7. **Report back** with the counts from step 3, the dry-run result, and the A vs B table. Then mark PR #7 ready for review.

## Approved rules still to implement (in `sma920_engine.py` `decide()`, with tests, before step 6)
- Skip any ticker with Close(T) under $5.
- Rank the day's BUY signals by 20-day average dollar volume (close x volume), highest first; ticker name breaks ties. This needs `volume` in the bars passed to the engine (the bot already fetches it; add it to `fetch_daily_bars`).
- Cap total open positions at 20: free slots = 20 minus held; buy in rank order until slots or buying power run out. Constants `MIN_PRICE = 5.0`, `MAX_POSITIONS = 20` at the top of the engine.
- Optional liquidity floor on 20-day average dollar volume: ask me for the number (suggested $10M).
- Add unit tests for each rule. Keep results deterministic.

## Later, only if I ask
- Signal-count study on the 2,825 universe, then one-at-a-time QC tests of extra quality filters (for example Close above SMA200).
- QC point-in-time universe (price over $5, ranked by dollar volume) to avoid survivorship bias in backtests.
