# DESKTOP HANDOFF PROMPT: SMA 9/20 Crossover Bot

Paste this first, then paste `sma920/handoff.md`. If they ever disagree, `handoff.md` and the code win; ask me.

## Goal
Finish and validate a deterministic, long-only daily SMA 9 / SMA 20 crossover bot for Alpaca PAPER trading, plus its QuantConnect backtest. Repo `quantscout-nlp/QuantScout-Cloud`, branch `claude/kind-euler-4gaeit`, folder `sma920/`, PR #7.

## Locked strategy (do not change, reinterpret or "improve")
- **Bars:** daily, completed bars only. T = last completed bar, T-1 = the one before.
- **Entry:** bullish cross on T (SMA9(T-1) <= SMA20(T-1) and SMA9(T) > SMA20(T)) AND Close(T) > SMA9(T) AND Close(T) >= $5. Buy at the next open (market-on-open).
- **Exit:** bearish cross on T and Close(T) < SMA9(T), sell at the next open. Plus a GTC stop at fill price - 2 x ATR14(T), placed by the 9:35 AM ET run. No profit target.
- **Size:** $1,500 per trade, shares = floor(1500 / Close(T)). Long only, one position per ticker.
- **Selection:** rank the day's buys by 20-day average dollar volume (highest first, ticker breaks ties). Max 20 open positions. Liquidity floor is OFF until I give a number.
- **Determinism:** one data source (Alpaca split-adjusted daily bars), fixed watchlist file, no randomness, idempotent order ids `SMA920-{ticker}-{date}-{action}`.
- **Schedule:** `signal` run 8:00 PM ET, `stop` run 9:35 AM ET.

## Scope
**In scope:** run tests, build the 147-symbol watchlist, dry run, schedule, QuantConnect backtests (version A, B, A again), report.
**Out of scope:** new indicators, extra filters, stop or target changes, other timeframes, other brokers, the 2,825-symbol universe, any change to `alpaca_momentum_bot.py` or its folder. If something seems better, tell me; do not build it.

## Isolation
- From `F:\Claude API AI Trading Bot\alpaca_momentum_bot.py` take ONLY the 147 ticker symbols. Copy no code, settings, journal or keys.
- Use this project's own `.env` with PAPER keys only. Ask me which Alpaca paper account to use.
- Never use live keys. The bot is hardcoded to the paper endpoint; keep it that way.

## Stop and ask me before
- Setting `DRY_RUN = False` or scheduling the runs.
- Setting the liquidity floor (suggest $10M, I decide).
- Editing `sma920_engine.py` (only to fix a bug; show me the failing test first).
- Anything that spends money, places orders, or touches the live account.

## Order of work
1. Setup and tests (expect 31 passed). 2. Build the watchlist from the 147 symbols. 3. Dry run, check 3 tickers by hand, run twice, confirm no duplicate orders. 4. Ask me, then go live on paper and schedule. 5. QuantConnect: A, B, A; the two A runs must have the same `Fill Fingerprint`. 6. Report.

## Report format (after each step)
Step done, what you ran, result in one line, anything that surprised you, next step. If a check fails, stop and show the output; do not work around it.
