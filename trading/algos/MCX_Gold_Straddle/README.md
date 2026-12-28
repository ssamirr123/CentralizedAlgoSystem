# MCX_Gold_Straddle — GOLDM evening short ATM straddle (paper only)

Research: `Obsidian/COMMODITY/MCX_C5_RESEARCH` REGISTRY **M14 row A** (the best of M11–M16).

| Rule | Value |
|---|---|
| When | Every MCX trading day, **17:30 candle close** (acts at 17:31:00) |
| Strike | ATM = the 100-pt strike with the smallest \|CE − PE\| among strikes whose CE **and** PE traded in the last 60 min; nearest GOLDM option expiry on or after today |
| Trade | **SELL 1 lot ATM CE + 1 lot ATM PE** at the last traded price (paper) |
| Stop | Each leg on its own: 1-minute close ≥ **1.725 × entry** → buy that leg back; the other leg carries on |
| Exit | **23:29 candle close** (acts at 23:29:30) — whatever is still open |
| Skip | No liquid ATM pair, no future price (market closed), or the process started after 17:36 |

**Backtest (M14 A, Apr 2022 – Nov 2026, 1 lot, 0.5% slippage):** 1,106 evenings, **+₹5.37 L**, t 5.5, win 69%,
worst day −₹31.6k, worst fall −₹40.1k; at 1% slippage +₹2.55 L (t 2.6). Last 2 years +₹3.74 L. 2023 only ~₹46k —
most of the profit came with the big gold premiums of 2025–26. Daily correlation with `MCX_Gold_Trend`'s gold leg −0.17
(they offset; together the worst fall was smaller).

## CRUDEOIL (added 28 Dec 2026)

Same rules, run side by side with GOLDM in the same process: sell the CRUDEOIL ATM CE + PE at the 17:30 candle close,
SL 72.5% above entry on each leg (checked on 1-minute closes), the rest closed at 23:29. 1 lot = Rs 100 per point,
strikes every 50, nearest-expiry options, ATM by put-call parity among strikes that traded in the last 60 minutes.
Journal strategy `crude_straddle`, sheet column `GSTR crude_straddle`.

Backtest (M17, `COMMODITY/MCX_C5_RESEARCH`, Jan 2021 - Nov 2026, 1 lot, 0.5% slippage): 1,469 evenings, +Rs12.07L,
t 9.0, win 68%, 59 of 71 months positive, worst evening -Rs23.2k, max fall -Rs36.2k; at 1% slippage +Rs5.52L (t 4.1).
Every year positive, but the last 2 years are thinner (+Rs3.42L; at 1% only +Rs0.80L), so the paper spread check matters
even more here than on gold. Daily correlation with the GOLDM straddle about 0.10.
Off switch: `MCX_STRADDLE_CRUDE_ENABLED=false` in `trading/.env`, then restart (gold is unaffected).
State file is now `{"day", "books": {"gold": ..., "crude": ...}}`; an older gold-only `{"book"}` file is still read.
`tools/paper_vs_backtest.py` reports each instrument against its own backtest.

## What the paper run measures
The biggest open question is **execution**: the backtest used last traded prices in thin GOLDM options.
Every fill therefore records **last price, best bid and best ask**, and the journal keeps two P&Ls:
- `net_rs` — at last traded price (what the backtest assumed, before slippage)
- `net_quotes_rs` — selling at the bid and buying back at the ask (what a market order would really get);
  `spread_cost_rs` = the difference.

The **spread filter** (skip if bid–ask > 1% of the mid on either leg) is **log-only** in paper:
`[SPREAD] WOULD SKIP ...` lines show the evenings it would have skipped.

Weekly check: `python3 trading/algos/MCX_Gold_Straddle/tools/paper_vs_backtest.py` (evenings, win rate, average per
evening at last price and at quotes, spread cost, worst evening — against the backtest benchmarks).
P&L table: `python3 trading/algos/MCX_Gold_Straddle/pnl.py [--month|--all]`.

## Go-live gate (decide after ~40–50 evenings, rules frozen until then)
1. Paper results inside the backtest range (win rate ≳ 60%, average per evening positive at quotes).
2. Spread cost ≤ ~0.5–1% of the premium per side. Above 1% the edge is gone — don't go live.
3. No bugs or missed exits. Then build live orders (limit orders at ~mid with a short timeout, a resting exchange stop at
   1.725 × entry right after each sale) and start with **1 lot** (~₹2.8 L set aside: ~₹2.4 L margin + cushion).
4. Pause live if it loses more than ~₹60k at 1 lot, or 3 evenings worse than −₹20k in a month, or spreads stay > 1%.

## Running it
- Paper only: `GOLD_STRADDLE_LIVE=true` is refused at start-up.
- Same server as `MCX_Gold_Trend` (it must run until after 23:30). Start any time before 17:30 (09:00 with the others is
  fine); it idles until 17:31 and stops after 23:56 or on a control-centre stop. Register **MCX_Gold_Straddle** in the
  control centre.
- Quotes: REST `getMarketData("FULL")` (LTP + depth + last trade time), polled once a minute for the open legs and once at
  entry for the chain around the future (± 1500), paced with `trading/common/angel_rate_limit`.
- Restart-safe: today's legs are restored from `runtime/state.json`; a stop hit while the process was down is only seen on
  the next minute check after the restart.
- Not yet: a combined MCX daily loss limit with `MCX_Gold_Trend` (add before live).

## Files
`config.py` (rules), `core.py` (pure logic: ATM pick, stops, exit, P&L at last price and at quotes), `instruments.py`
(GOLDM options/futures from the scrip master), `quotes.py` (FULL quotes), `main.py` (paper loop), `journal.py`, `pnl.py`,
`monitor.py` (control-centre heartbeat), `tools/paper_vs_backtest.py`. Tests: `tests/algos/test_mcx_gold_straddle.py`.
