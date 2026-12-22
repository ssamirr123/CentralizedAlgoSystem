# MCX_Gold_Trend — Gold Mini + Silver Mini trend following (paper only)

Prithvi's M3 trend rules on **MCX Gold Mini futures, 1 lot**, traded **09:00–23:30 and flat at 23:30** (no overnight).
Research: `Obsidian/COMMODITY/MCX_C5_RESEARCH` — M3 (rules) and **M6 W3** (this window).

| Rule | Value |
|---|---|
| Signal | 1-hour candles (calendar hours); RSI(14) crosses above 60 → long setup, below 40 → short (Wilder RSI/ATR) |
| Entry | signal-candle high + ATR/2 (long) / low − ATR/2 (short), rounded to ₹10; fills when a later 1-minute bar touches it |
| Stop | R = 2 × ATR (rounded up to ₹10); stop = entry ∓ R |
| Trail | every time price reaches entry ± k·R the stop moves to entry ± (k−1)·R; no target |
| Window | signals/orders only 09:00–23:30; open position closed at 23:30 (previous minute's close − 1 tick) |

**Backtest (M6 W3, Jan 2021 – Dec 2026, 1 lot, after charges):** 600 trades, win 39%, +₹10.38 L, t 3.33, worst fall
−₹1.13 L, worst day −₹21k, longest losing streak 12. Most of it came in 2025–26; 2021 lost −₹26k.
Margin ≈ ₹1.1 L per lot (≈9% of the contract; check the broker); suggested capital ≈ ₹2.3 L.

## Silver Mini leg (added Dec 2026, paper)
The same rules, window and 23:30 exit also trade **MCX Silver Mini (SILVERM, 5 kg, ₹5 per point), 1 lot**, with its own
core, contract, state and journal rows (strategy `silver_trend`; gold stays `gold_trend`).

| W3 window, 1 lot, after charges | Trades | Net | t | Worst fall |
|---|---|---|---|---|
| SILVERM 2021–2026 | 658 | +₹6.10 L | 1.43 | −₹1.83 L |
| SILVERM 2021–2025 (without the 2026 rally) | 559 | +₹1.47 L | 1.17 | −₹1.04 L |
| GOLDM + SILVERM 2021–2026 | — | +₹16.32 L | — | −₹2.02 L |

Silver is clearly the weaker leg intraday (2025 alone only +₹8k; most of the profit is 2026). Judge it on its own row of
the paper report. Turn it off with `MCX_SILVER_ENABLED=false` in `trading/.env` (gold carries on unchanged).
Extra margin ≈ 10% of one contract (5 kg × price per kg) — check the broker. The weekly check (`trading/weekly_check`) still
compares only `gold_trend` with its baseline.

## Files
- `core.py` — the whole strategy, pure (no broker/clock). Used by the live loop **and** the replay, so they cannot drift apart.
- `main.py` — paper loop: login → contract → warm-up → live 1-minute bars → events → journal/state/heartbeat → report.
- `feed.py` — SmartWebSocketV2 (MCX, exchange type 5) ticks → 1-minute bars per instrument (one socket, both tokens); REST LTP polling if the socket is quiet.
- `instruments.py` — GOLDM / SILVERM futures from the scrip master; trades the nearest contract with > `ROLL_DAYS` (5) days to expiry.
- `journal.py`, `pnl.py` — closed trades in `runtime/journal.csv`; `python pnl.py [--month|--all]`.
- `monitor.py` — control-centre heartbeat + day P&L (realised + open MTM).
- `tools/replay.py` — runs `core.py` over the research data and compares with the backtest trades.

## Verified
- `python3 trading/algos/MCX_Gold_Trend/tools/replay.py --data "<GOLDM data>" --compare "<m6_GOLDM_W3.csv>"`
  → **600 of 600 trades identical** to the backtest (entry, exit, times).
- `... tools/replay.py --data "<SILVERM data>" --mult 5` → 658 trades (Dec 2026).
- `pytest tests/algos/test_mcx_gold_trend.py` (indicators vs pandas, entry/stop/ladder, 23:30 exit, window, warm-up, contract pick, journal).

## Running it
- Paper only. `GOLD_LIVE=true` is **refused at start-up** — live orders (an MCX buy-stop/sell-stop entry and a stop order
  that is modified on every ladder step) are not built yet; build them only after the paper run passes.
- Start before 09:00 on MCX trading days; it stops after 23:56 (MCX closes 23:30 in summer, 23:55 in winter) or on a
  control-centre stop, and prints the same `[REPORT]` table as NEP.
- **Server:** needs a box that runs 08:55–23:59. The current schedule stops all algos at 15:27/15:30/15:33 and powers
  servers off at 16:00 — run this on a separate MCX server (or exclude it and move that server's shutdown).
- Register `MCX_Gold_Trend` in the control centre on that server.
- On every start the RSI/ATR are rebuilt from ~45 days of 1-minute history of the trading contract (no trading during the
  warm-up). Right after a roll the indicators use the new contract's own history (the backtest used a back-adjusted
  front-month series) — small differences for a day or two are expected.
- If the process restarts during the day, open positions (each instrument) are restored from `runtime/state.json`
  (an older gold-only state file is still read); a stop hit while it
  was down is not detected — keep restarts rare.

## Go-live rules (same as NEP's)
After ~6 months of paper: paper P&L within ~10–15% of a replay of the same period, no day worse than −₹21k, no bugs or
missed exits in the last 2 months → then build live orders and start with 1 lot (≈ ₹2.3 L set aside).
