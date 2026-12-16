# NiftyPositionTrade — weekly-Supertrend quarterly NIFTY condor (paper only)

Positional NIFTY options strategy ("Next Level Leap" report, Dec 2026), **1 lot**, about **3 trades a year**,
each held weeks to months. One decision a day at **15:20** on the last price. Research: `NIFTY_DTE_EDGE_RESEARCH`
REGISTRY **P83** (independent retest pending: needs NSE daily bhavcopy — `code/p83_download_bhavcopy.py`).

## Rules
| Rule | Value |
|---|---|
| Direction | **weekly Supertrend(10, 3)** of NIFTY on **completed** weekly candles (weeks end Friday; a Sat/Sun special session belongs to the next week) — green → **call condor**, red → **put condor** |
| Expiry | nearest **quarterly** expiry (monthly expiry of Mar/Jun/Sep/Dec) **≥ 45 calendar days** away |
| Strikes | K = NIFTY rounded to the nearest 1,000. Call: **B K CE / S K+1000 / S K+2000 / B K+3000**. Put: **B K PE / S K−1000 / S K−2000 / B K−3000** |
| Size | debit D = buys − sells (max loss); max profit = 1000 − D |
| Target | **half the max profit**: condor value − D ≥ (1000 − D)/2 |
| Other exits | weekly colour turns against the trade (and the opposite condor opens the same day); **last trading day before a Budget month** (every February + July after an election: 2019, 2024); **expiry day** |
| Entries (one condor at a time) | weekly colour change; after a Budget month or an expiry (from the next day): first day weekly and daily Supertrend(10,3) agree; after a target: daily turns against the weekly, then back |
| Blocked | no entry in a Budget month or on the day before it; an armed entry waits until all four legs have a price |

`core.py` is the whole strategy (pure, no broker/clock) and is used by the live loop and `tools/replay.py`.
Replayed on NIFTY daily prices 2021–2026 it reproduces the report's entry dates and strikes (17 of 19 exact; the
others differ by 1–5 days through tiny daily-Supertrend differences or Muhurat sessions missing from the spot file).

## Running it
- **Paper only.** `NPT_LIVE=true` is **refused at start-up** — live orders (4 legs, buys first) are not built yet; build
  them only after P83 passes and a paper period.
- Started by the 09:00 schedule; does nothing until **15:20**, then decides once, prints `[DECISION]`, any
  `[ENTRY]` / `[EXIT]`, the `[REPORT]` table, and stops (before the 15:27 stop-all). Dashboard Live P&L = the open
  condor's unrealised P&L (updated every 15 min while running); Day P&L = realised after charges.
- Paper fills: last price ± 0.5% (the backtest's slippage) + NSE option charges → `runtime/journal.csv`.
- The open condor and the wait/arm state live in `runtime/state.json` (survives restarts and the nightly server stop).
  If the algo misses a day, a weekly flip is still detected next time (last weekly colour is saved); a condor that
  expired while stopped is settled at intrinsic from that day's spot (logged).
- **First start:** no position, waiting for a fresh trigger (the last report trade hit its target on 8 Dec 2026, so the
  next entry is a daily pullback-and-back, a weekly flip, or the first day after the next expiry/Budget).
- Register **`NiftyPositionTrade`** in the control centre on the NSE server (same box as NEP).
- `python3 trading/algos/NiftyPositionTrade/pnl.py [--all]` — realised P&L and the open condor.

## Capital
Debit ₹8.6k–37.7k per condor in the report; Zerodha's calculator asked ₹1.07–1.33 L while placing the 4 orders
(16 Dec 2026). Suggested ₹1.5–2 L per lot.

## Tests / replay
- `pytest tests/algos/test_nifty_position_trade.py`
- `python3 trading/algos/NiftyPositionTrade/tools/replay.py --spot <2018to2026_Nifty_Spot.csv> --bhav <NIFTY_quarterly_options_daily.csv.gz> --expiries <Expiry_2018to2026.csv>`
