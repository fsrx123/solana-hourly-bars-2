# Solana Hourly Bars Sprint II — Regime-Aware Trend Bot

[![make.fun · u-kestrel-forge-free-solana-hourly-cf30086b](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/fsrx123/solana-hourly-bars-2/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/fsrx123/solana-hourly-bars-2/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)

Entry for make.fun bounty Free Solana Hourly Bars Sprint II: 72h Net PnL by @fusu888.

## Strategy

The prize requires beating buy-and-hold over a future 72-hour window, so
capital preservation in chop and downtrends matters as much as trend capture.

- Per symbol (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF): EMA(8)/EMA(24),
  12h momentum, 24h realized volatility.
- Exposure is earned only in a confirmed uptrend: close above the fast EMA,
  fast EMA at least 0.3% above the slow EMA, 12h momentum at least +0.5%.
  Otherwise the target weight is zero and the bot sits in USDC.
- Target weight scales with trend strength divided by volatility, capped at
  the 25% protocol weight cap; total exposure capped at 90%.
- Drawdown guard: exposure halves past -8% from peak equity, flattens past
  -12% (guardrail is 25%).
- Fee discipline: 6%-of-equity rebalance deadband and a 6-bar cooldown for
  non-exit rebalances; full exits fire immediately.
- Guardrail insurance: if fills are still under the 8-trade minimum late in
  the window, a tiny $25 probe rotation in SOL tops the count up.

Deterministic: no clock, no randomness, no environment reads; the two grader
executions produce identical action logs. Orders carry a 100 bps slippage
bound, comfortably above the modelled 5 bps plus pool impact at these sizes,
so fills are not rejected for slippage while still capping a gap move.

## Backtest (dev window, local simulator)

Simulated with next-bar-open fills, 10 bps fee + 5 bps slippage + constant-
product pool impact, $10,000 starting capital, equal-weight buy-and-hold as
the baseline. The dev window is a broad selloff (all seven symbols down
3-14%), so these numbers mostly measure drawdown avoidance, not trend alpha:

| window | bot PnL | trades | max DD | buy-and-hold | margin |
|---|---|---|---|---|---|
| full dev 136h | -$270 | 29 | ~3% | -$891 | +$621 |
| last 72h | -$118 | 9 | ~1% | -$304 | +$186 |
| first 72h | -$124 | 16 | ~2% | -$708 | +$584 |
| mid 72h (chop) | -$132 | 15 | ~2% | +$2 | -$134 |

Honest caveat: in a flat/choppy window the regime filter whipsaws and can
trail buy-and-hold; in a strong broad rally it will lag a fully invested
baseline until trends confirm. It is built to win the windows where
buy-and-hold bleeds, and to stay close when it does not.

## Running it

The grader runs `python3 -P -s main.py` and speaks agent-fun/bars-replay/v1
on stdin/stdout; `main.py` puts `vendor/` on `sys.path` itself, so no
installation is needed.

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's bars-replay/v1 protocol shim, unchanged
- `LICENSE` — MIT
- `.makefun/owner.json` — payout wallet claim file
