# Weekly paper-vs-backtest check

One report a week for NEP, SEP, MCX_Gold_Trend, NiftyPositionTrade and MCX_Gold_Straddle (GSTR). It reads files only:
`runtime/journal.csv`, `runtime/fills.csv` and `logs/<date>/app.log` of each algo. No broker login.

| Section | What it answers |
|---|---|
| 1. Result vs backtest | Is each sleeve's week normal for that strategy? The week's net is compared with that sleeve's own backtest weeks × live lots (`baseline.json`). **GREEN**: inside p10..p90 or better. **AMBER**: bottom 10%, no trades when the backtest usually trades, or far too many. **RED**: worse than the worst backtest week, or the paper fall from peak exceeds 1.5× the backtest MDD. |
| 2. Execution | From `fills.csv`. Slippage = fill vs LTP when the order went in. Drift = LTP vs the price the rules used. Latency on live orders. |
| 3. Health | Restarts, failed entries and exits, API failures, access-rate errors, websocket drops and feed gaps, per day. |
| 4. Replay match (optional, Mac) | The live code replayed on the week's data vs the paper legs: matched, missed and extra trades. |

**Standing rule** (agreed in advance): 2 RED weeks in a row → cut that sleeve to 1 lot. 3 → pause it.
One bad week alone means nothing.

## Run

    python3 -m trading.weekly_check.check                          # this week, Monday -> today
    python3 -m trading.weekly_check.check --week-ending 2026-12-18 --send

Cron on each algo server (server clock in IST), Friday 23:45: after Gold closes at 23:30 and before the 00:05 shutdown:

    45 23 * * 5 cd /path/to/CentralizedAlgoSystem && python3 -m trading.weekly_check.check --send >> trading/logs/weekly_check.log 2>&1

The report is saved to `trading/data/weekly_check/<date>.md`. `state.json` there keeps the RED streaks.
Algos that don't run on that server show as INFO.

## Replay match (on the Mac, once the week's data is in the data folder)

    cd trading/algos/NiftyEdgePortfolio && python -m replay.replay --data "<data>" --from 2026-12-14 --to 2026-12-18
    python3 -m trading.weekly_check.check --week-ending 2026-12-18 --algos-dir <copy of the server's algos runtime> --replay NEP=replay_trades.csv

## Baseline

`baseline.json` = weekly net per lot from the backtest / live-code replay trade lists. Rebuild it on the Mac
after a strategy changes, then commit it:

    python3 -m trading.weekly_check.build_baseline --vault "/Users/samirkuila/Trading Strategy/Obsidian"

## Daily summary (Telegram)

`daily.py`: today's net and the week so far by sleeve, open NEP/SEP legs, health counts and fills. It runs at 15:40 (after NEP/SEP) and 23:40 (after Gold), Mon–Fri, IST server clock:

    40 15 * * 1-5 cd /trading-app && /trading-app/venv/bin/python3 -m trading.weekly_check.daily --send >> /trading-app/trading/logs/daily_report.log 2>&1
    40 23 * * 1-5 cd /trading-app && /trading-app/venv/bin/python3 -m trading.weekly_check.daily --send >> /trading-app/trading/logs/daily_report.log 2>&1

The bots and chats come from `trading/.env`. Each report picks the first one set:

| Report | 1st | 2nd | 3rd |
|---|---|---|---|
| Weekly check (`check.py`) | `TELEGRAM_WEEKLY_BOT_TOKEN` / `TELEGRAM_WEEKLY_CHAT_ID` | `TELEGRAM_REPORT_BOT_TOKEN` / `TELEGRAM_REPORT_CHAT_ID` | `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` |
| Daily summary (`daily.py`) | `TELEGRAM_DAILY_BOT_TOKEN` / `TELEGRAM_DAILY_CHAT_ID` | `TELEGRAM_REPORT_BOT_TOKEN` / `TELEGRAM_REPORT_CHAT_ID` | `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` |

Two bots (@samir_weekly_algo_reports_bot, @samir_Daily_algo_reports_bot): set the WEEKLY_* and DAILY_* pairs. Send `/start` to each bot once first, or Telegram answers `chat not found`. NEP/SEP forward every log line to Telegram only if `TELEGRAM_FORWARD_LOGS=true` (off by default). Every send prints `[TELEGRAM] sent` or `[TELEGRAM] failed: <reason>`.

## Google Sheet — daily P&L per strategy (Dec 2026)
`daily.py --send` (the 15:40 and 23:40 cron runs) also writes one row per day to the "Daily PnL" tab of a Google
Sheet: `Date | Total | NEP st10 | SEP btst150 | GOLD silver_trend | GSTR gold_straddle | GSTR crude_straddle | …` (net after charges, from each algo's
journal). The 23:40 run overwrites the same day's row with MCX added; new strategies get a new column by themselves.
- Sheet side: `gsheet_apps_script.js` (formats the tab: green profit, red loss, blank = no trade, dd/mm/yyyy) pasted into
  the sheet (Extensions → Apps Script), deployed as a Web app with
  **Execute as: Me** and **Who has access: Anyone**; Script Property `TOKEN` = a random password.
- Server side, `trading/.env` only: `GSHEET_WEBHOOK_URL=<…/exec>` and `GSHEET_TOKEN=<same password>`.
- Not configured → skipped. Days when no algo ran (no log) → nothing written. `--no-sheet` = Telegram only.
- Backfill a past day: `python3 -m trading.weekly_check.daily --day 2026-12-22 --sheet`.
