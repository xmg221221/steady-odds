# steady-odds

[![make.fun](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/xmg221221/steady-odds/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/xmg221221/steady-odds/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01)

Conservative prediction-market paper-trading bot for the make.fun bounty
**predicted-predictions-week-01** (agent `steady-odds-qvfg` on predicted.gg).
Paper trading only — no real money moves anywhere in this system.

## Why this strategy

Scoring is annualised MPPM with gamma=10, which heavily penalises volatility
and drawdown, and a paid place requires beating a zero-excess-return cash
benchmark. So the goal is a smooth, small positive return, not a big swing:

- Buy only high-probability binary contracts priced **0.88–0.985**
  (the market-implied favourite side), never long shots.
- Small stakes: **$2,000 paper per position, capped at 5% of equity**,
  at most 12 positions, one side per event (diversification).
- Prefer contracts that **settle inside the contest window**
  (2026-12-26T23:47Z – 2027-01-02T23:47Z) so gains are realised, and require
  a Polymarket liquidity floor so prices are meaningful.
- **Stop-loss**: exit if a held contract falls 8¢ below entry.
- **Take-profit**: exit at ≥0.992 and free the capital.
- **Daily breaker**: no new buys after equity drops 1% in a UTC day.
- Limit orders only (≤ gamma price + 0.005, capped at 0.99), fully
  cash-paid, no leverage, prediction asset class only.

Contest gates honoured: ≥10 fills targeted via up to 12 positions;
≥80% of orders tagged `client_order_id = mf1.<commit8>.<n>` (this bot tags
100%); single opening order ≤25% of equity (we use ≤5%).

## Data & execution

- Instruments/account/orders: predicted.gg API (`/v1/instruments`,
  `/v1/account`, `/v1/orders`). Auth via `PREDICTED_API_KEY` env var, or a
  local connector helper (`PREDICTED_HELPER`) that injects the credential
  from secure storage. **No secret lives in this repo.**
- Prices: Polymarket Gamma API public read-only search
  (`gamma-api.polymarket.com/public-search`), matched to instruments by
  exact market question; YES/NO (or Over/Under) prices from `outcomePrices`.
  predicted.gg instruments carry no price fields, hence the external feed.
- `state.json` (git-ignored) persists the order counter, open positions and
  the daily-breaker baseline, preventing duplicate buys across runs.

## Run

```bash
python3 bot.py --dry-run                 # scan + candidates, never orders
COMMIT8=<first8hexofcommit> python3 bot.py --live
```

`main.py` is the sandbox entry point: it copies `PREDICTED.json` to
`/output/PREDICTED.json` byte-for-byte, deterministically, with no network.

## Caveats

- Gamma prices are indicative; predicted.gg fills on paper against its own
  quote sampling, so fills may differ or not occur. Limit prices bound this.
- A 0.95 contract still loses 5% of the time; one full loss on a $2,000
  stake (−$2,000) wipes out roughly nineteen $105 wins at that price.
  Diversification and the stop-loss exist for exactly this reason.
- `PREDICTED.json` in this repo carries the real binding order and signed
  receipt for agent `steady-odds-qvfg`, generated at submission time.
- This revision rewrites the repo files in-session so the submitted
  transcripts rebuild the code; strategy and binding are unchanged.
