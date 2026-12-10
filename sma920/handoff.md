# HANDOFF: SMA 9/20 bot, remaining steps (run on your Windows machine)

Paste this whole file into Claude Desktop (Claude Code, local) with the repo open. Do the steps in order and stop at the first failure.

## Context
- Repo: `quantscout-nlp/QuantScout-Cloud`, branch `claude/kind-euler-4gaeit` (draft PR #7). Work in `sma920/`.
- Strategy: daily SMA9/SMA20 bullish cross, buy next open, exit on bearish cross with Close below SMA9 (added 2026-12-10), 2xATR14 stop, $1,500 per trade. Rules live in `sma920_engine.py`. Do not change the crossover or exit logic; the only engine changes allowed are the approved selection rules below.
- Alpaca PAPER only. Keep `DRY_RUN = True` in `sma920_bot.py` until step 5.

## Steps
1. **Setup.** `git pull`, then `pip install -r sma920/requirements.txt`. Confirm `.env` has `ALPACA_PAPER_API_KEY` and `ALPACA_PAPER_SECRET_KEY` (paper keys only, never the live ones).
2. **Tests.** In `sma920/`: `python -m pytest -q`. Expect 31 passed.
3. **Watchlist = my 147-symbol list.** It lives in my local bot `F:\Claude API AI Trading Bot\alpaca_momentum_bot.py` (the watchlist variable), not in this repo. Copy those 147 symbols to `sma920/raw_symbols.txt`, then run `python build_watchlist.py raw_symbols.txt`. Report parsed/kept/dropped counts (expect about 147; list any dropped). Commit `universal_watchlist.txt` (not `raw_symbols.txt`).
   - Later option: my 2,825-symbol universe (market cap over $500M, price over $5, no ETFs, built from massive.com S3 flat files, relayed through Railway). Use it only after steps 4 and 5 below, and only if I ask.
4. **Dry run.** After 4:30 PM ET on a trading day: `python sma920_bot.py signal`. Check `sma920_journal.csv` against 3 tickers by hand (SMA9/SMA20 on T and T-1). Run it a second time and confirm no duplicate orders. Report the "Evaluated X of Y tickers" line; X should be close to Y.
5. **Go live on paper (ask me first).** Set `DRY_RUN = False`. Schedule in Windows Task Scheduler, in my local time converted from ET: `python sma920_bot.py signal` at 8:00 PM ET, and `python sma920_bot.py stop` at 9:35 AM ET, both on trading days.
6. **QuantConnect backtest.** In a QC cloud project upload `quantconnect/main.py`, `sma920_engine.py` and `universal_watchlist.txt` (unchanged). Run with project parameter `version=A`, then `version=B`, then `A` again. Compare total return, CAGR, max drawdown, Sharpe, win rate, avg win/loss, trades. The two `A` runs must show the same `Fill Fingerprint`.
7. **Report back** with the counts from step 3, the dry-run result, and the A vs B table. Then mark PR #7 ready for review.

## Selection rules (already implemented and tested in `sma920_engine.py`; constants at the top)
- `MIN_PRICE = 5.0`: skip any ticker with Close(T) under $5.
- Buys are ranked by 20-day average dollar volume (highest first, ticker breaks ties).
- `MAX_POSITIONS = 20`: free slots = 20 minus positions held, plus any being sold; buys stop when slots or buying power run out.
- `MIN_AVG_DOLLAR_VOLUME = 0.0` (floor is OFF). Before step 4, ask me for a number (suggested $10,000,000) and set it.
- Bars now carry `volume`; the bot and the QuantConnect algorithm pass it through. Do not change these rules.

## Isolation rules (no cross-project contamination)
- From `F:\Claude API AI Trading Bot\alpaca_momentum_bot.py` take ONLY the list of 147 ticker symbols. Do not copy, import or modify any of its code, settings, journal or strategy.
- Do not edit anything under `F:\Claude API AI Trading Bot\`.
- Strongly recommended: give this bot its own Alpaca PAPER account and keys (`ALPACA_PAPER_API_KEY`, `ALPACA_PAPER_SECRET_KEY` in this project's own `.env`). If it shares the momentum bot's paper account, that bot's positions in the same tickers will block SMA920 buys and count toward the 20-position cap. Ask me which account to use before step 4.

## Later, only if I ask
- Signal-count study on the 2,825 universe, then one-at-a-time QC tests of extra quality filters (for example Close above SMA200).
- QC point-in-time universe (price over $5, ranked by dollar volume) to avoid survivorship bias in backtests.
