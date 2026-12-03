# HANDOFF: SMA 9/20 bot, remaining steps (run on your Windows machine)

Paste this whole file into Claude Desktop (Claude Code, local) with the repo open. Do the steps in order and stop at the first failure.

## Context
- Repo: `quantscout-nlp/QuantScout-Cloud`, branch `claude/kind-euler-4gaeit` (draft PR #7). Work in `sma920/`.
- Strategy: daily SMA9/SMA20 bullish cross, buy next open, exit on bearish cross, 2xATR14 stop, $1,500 per trade. Rules live in `sma920_engine.py`. Do not change strategy logic.
- Alpaca PAPER only. Keep `DRY_RUN = True` in `sma920_bot.py` until step 5.

## Steps
1. **Setup.** `git pull`, then `pip install -r sma920/requirements.txt`. Confirm `.env` has `ALPACA_PAPER_API_KEY` and `ALPACA_PAPER_SECRET_KEY` (paper keys only, never the live ones).
2. **Tests.** In `sma920/`: `python -m pytest -q`. Expect 19 passed.
3. **Universal watchlist.** Save my 2,825-symbol list as `sma920/raw_symbols.txt` (ask me to paste it if it isn't there). Run `python build_watchlist.py raw_symbols.txt`. Report parsed/kept/dropped counts. Commit `universal_watchlist.txt` (not `raw_symbols.txt`).
4. **Dry run.** After 4:30 PM ET on a trading day: `python sma920_bot.py signal`. Check `sma920_journal.csv` against 3 tickers by hand (SMA9/SMA20 on T and T-1). Run it a second time and confirm no duplicate orders. Report the "Evaluated X of Y tickers" line; X should be close to Y.
5. **Go live on paper (ask me first).** Set `DRY_RUN = False`. Schedule in Windows Task Scheduler, in my local time converted from ET: `python sma920_bot.py signal` at 8:00 PM ET, and `python sma920_bot.py stop` at 9:35 AM ET, both on trading days.
6. **QuantConnect backtest.** In a QC cloud project upload `quantconnect/main.py`, `sma920_engine.py` and `universal_watchlist.txt` (unchanged). Run with project parameter `version=A`, then `version=B`, then `A` again. If 2,800+ symbols is too slow or exceeds my QC tier, run on the first 500 symbols and report that. Compare total return, CAGR, max drawdown, Sharpe, win rate, avg win/loss, trades. The two `A` runs must show the same `Fill Fingerprint`.
7. **Report back** with the counts from step 3, the dry-run result, and the A vs B table. Then mark PR #7 ready for review.

## Decisions to raise with me before step 5
- **Buying-power priority.** With ~2,800 symbols, several signals can fire the same day, and the engine funds BUYs in alphabetical order, so tickers starting with A win ties. Ask me for a fixed ranking rule (for example highest dollar volume) or a daily cap on new positions.
- **Penny/illiquid names.** A $1,500 order in a very low-priced or thin stock fills badly. Ask me for a minimum price and minimum average daily volume filter.
- **Position cap.** Ask whether to cap total open positions (for example 20).
