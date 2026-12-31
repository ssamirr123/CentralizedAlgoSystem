# NiftyEdgePortfolio

One process that runs the four NIFTY option-selling strategies picked from the
Nov 2026 backtests (Trading Brain → *Algo Portfolio* / *Best Algo Cases*), each as an
independent plug-in with its own on/off switch, lots, order tag, state and P&L.

**Paper by default.** Real orders only with `NEP_LIVE=true` (env or `trading/.env`). `BOT_DRY_RUN` is ignored on purpose, so another algo going live can't switch this one live.

| Plug-in | Rules (exactly as backtested) | Lots |
|---|---|---|
| `strangle60` | Expiry day. 09:19 close: CE ≥ ATM and PE ≤ ATM nearest ₹60 (skip if > ₹18 away). 09:20 close: sell both. Exit a leg when a 1-min close ≥ 2× entry. Exit 15:15. | 2 |
| `straddle0920` | Expiry day. 09:20 close: ATM = strike nearest spot; sell the ATM CE and PE. Exit a leg when a 1-min close ≥ 1.3× entry (legs independent, no trail). Exit 15:15. Backtest NIFTY_0DTE_STRADDLE_0920_SL30 (Obsidian/NIFTY/PODCAST_STRADDLE_STRANGLE_TEST): ₹2.06L per lot 2021 → Dec 2026, max DD −₹12.7k, positive every year. Added 6 Dec 2026 — paper first. | 1 |
| `otm4_1day` | DTE1. 09:20 close: sell CE ATM+200 and PE ATM−200. SL: 1-min close ≥ 1.5× entry (overnight too). Exit expiry day 15:15. | 1 |
| `btst9` | Daily. 09:20 close: per side, strike nearest ₹100 (next weekly on expiry day). Sell on the candle after a close ≤ 50% of that. SL 1.5× on closes. Exit next session 09:20. | 2 |
| `st10` | 10-min Supertrend(10,3) on spot. On a flip, close the short and sell the ATM option against the trend (PE in an up-trend, CE in a down-trend), next weekly on expiry day; roll at 09:20 on expiry day. Naked, held overnight. | 1 |
| `stbt` | Daily "Sell Today Buy Tomorrow". Range = spot 09:15–11:14. First 1-min close beyond it (11:15–15:15): UP → sell PE ATM+200, DOWN → sell CE ATM−200 (next weekly on expiry day). SL: spot 0.5% against, on 1-min high/low, overnight included. Exit next session 09:35. Added 26 Nov 2026 — paper first. | 1 |
| `upsurge_ce` | Option **buying** (P44, Upsurge masterclass). NIFTY near-month **futures** 3-min bars: close > Supertrend(10,3), RSI(14) > 75, close > pivot R1, close > upper Bollinger(20, 3.5), Williams %R > −10 → BUY nearest-expiry CE with premium nearest ₹250. Exit: bar close < Supertrend, 15% stop on 1-min option closes trailed 15/15, or 15:15. Intraday. Added 1 Dec 2026 — paper first. | 3 |
| `upsurge_pe` | Option **buying** (P44). NIFTY **spot** 3-min bars from the 09:20 bar: close < lower Bollinger(20, 3), RSI < 25, close < S1, ADX(14) < 30, close < Supertrend(10,4) → BUY PE nearest ₹250. Exit: bar close > Supertrend, 20% stop, or 15:15. Added 1 Dec 2026 — paper first. | 3 |
| `nifty_btst_option_buy` | NIFTY_BTST_Option_Buy - option **buying**, overnight (P63, Sanket / Sahi podcast). Every session (nearest weekly; next weekly on expiry day). 09:20 close: arm the CE and the PE whose premium is nearest ₹62.5, only if within ₹50–75. BUY a side when its 1-min close ≥ 1.5× the 09:20 premium (09:21–15:25, once per side per day). Stop: 1-min close ≤ 0.5× entry, overnight included. Exit next session 09:24 close (= 09:25 open). No target. Backtest Feb 2019 → Dec 2026 ₹5.38L/lot, MDD −₹52.6k, every year positive but fading (2025 +₹6k). Shared code with SEP `btst150`. Added 9 Dec 2026 — paper first. | 1 |

## SensexEdgePortfolio
SENSEX strategies run as a separate process (`../SensexEdgePortfolio`) on this engine. The daily loss limit counts both algos: each writes `runtime/day_pnl.json` and reads the other's (`DAY_PNL_FILE` / `PEER_DAY_PNL_FILES` in config.py).

## Layout
```
main.py            startup: log tee, PID file, trading-day check, scrip master, login, websocket, engine
config.py          DRY_RUN, per-strategy enabled/lots/tags, strategy parameters, risk limits
engine.py          0.5 s loop: on_minute() per closed candle per strategy (isolated), intrabar checks, reconcile
context.py         the interface strategies use (prices, open_leg/close_leg, state); Leg dataclass; charges model
live_context.py    Angel One implementation of context.py (paper fills in DRY_RUN)
instruments.py     scrip master -> (expiry, strike, CE/PE) -> symbol/token; expiries; trading days; DTE
feed.py            websocket LTP cache with resubscribe-on-reconnect; batched REST quotes
broker/orders.py   LIMIT orders that walk toward the market, MARKET remainder for exits, ordertag,
                   CARRYFORWARD, resting STOPLOSS_LIMIT, rate-limit throttle (from DoubleStraddelAlgo)
risk/guard.py      daily loss limit, portfolio drawdown stop + HALT file, margin check,
                   disaster stops, broker-SL fill detection, manual-trade guard
state/store.py     multi-day JSON state (overnight legs + indicator state survive restarts)
state/journal.py   closed trades with charges -> runtime/journal.csv; equity peak for the drawdown stop
strategies/        strangle60.py  straddle0920.py  otm4_1day.py  btst9.py  st10.py  stbt.py  upsurge.py  btst_option_buy.py  (+ base.py)
indicators.py      Supertrend / RSI / Bollinger / Williams %R / ADX (batch = backtest; Runner = incremental, same values)
replay/            replay.py (runs the live strategy code on your 1-min CSVs) + compare_backtest.py
```

## Timing convention
Minute `m` = the candle that has just closed (0 = 09:15 … 374 = 15:29). Every rule
acts on candle **closes**, about 2 s after the candle closes - the same prices the
backtests used. Stop checks are on 1-min closes (not ticks). Ticks are used only for
the optional *disaster* stop (3× for the strangle, 2.25× for OTM4/BTST 9) and the
resting broker SL at the same level, which protects a short if this process dies.
An exit signalled on the 15:29 close is executed at the next session's open.

## Validation: replay vs backtest (all of 2021 → 6 Oct 2026)
`python -m replay.replay --data "<data folder>" --from 2021-01-01 --to 2026-10-06 --full-history --strategies strangle60,otm4_1day,btst9,st10`
then `python -m replay.compare_backtest --replay replay/replay_trades.csv --research "<…>/NIFTY_DTE_EDGE_RESEARCH/results"`.

| Strategy | Exact trade matches |
|---|---|
| strangle60 | 346 / 346 (100%) |
| otm4_1day | 581 / 591 (98.3%) |
| btst9 | 742 / 767 (96.7%) |
| st10 | 1,713 / 1,736 (98.7%) |
| stbt | 69 / 69 trades Jan–Apr 2024 (same strikes and entry times; SL exits 1 min later in replay) |
| straddle0920 | 604 / 612 legs 2021 → 23 Nov 2026 (same strikes and entry prices, same SL/15:15 exit for every matched leg); the 4 missing expiries (2021-12-02, 2022-09-01, 2022-12-01, 2026-10-13) are gaps in the replay spot file |
| upsurge_ce + upsurge_pe | 186 / 186 trades 2021 → Nov 2026 (same dates, times, strikes and entry prices; the 80 SL exits fill 1 min later in replay, ~0.5 pt/trade). Replay needs `NIFTY_FUT_near_1min.csv` in the data folder for upsurge_ce. |
| nifty_btst_option_buy | Live code vs the P63 backtest, Feb 2019 → 1 Dec 2026 (`NIFTY_DTE_EDGE_RESEARCH/code/p63_replay_compare.py`, same costs): 1,304 of 1,397 trades on the same day/side (1,302 same strike); replay ₹4.84L (t 2.96, MDD −₹57.0k) vs backtest ₹5.38L (t 3.26, MDD −₹52.6k). Entries on 1-min closes ~1.9% higher; the 93 backtest-only first-touch trades (high touched +50%, close never did) netted −₹1.92L. By year 2019–26: 65k / 1.00L / 80k / 1.07L / 54k / 66k / −2k / 14k. 2019–20 needs Expiry.csv and the near-month future extended back (see nep_v4_make_fut_2019.py). |

Every difference traced so far is a limitation of the research panels, where the live
code follows the rule correctly: strikes outside the panel's ±500 window, the next
weekly missing around special Saturday sessions (e.g. 2024-02-29, 2025-01-30), days
missing from the data (e.g. 2021-12-01), and float32 rounding when a close equals the
stop exactly.

## Holiday guard
On top of the NSE calendar check at startup (`trading.common.market_calendar`, verified for 2025-2026 only),
the engine sends NO order - entry or exit - until the NIFTY index price has changed at least 3 times that day
(websocket ticks, or two different REST quotes if the websocket is down). On a holiday the index never moves,
so nothing can become an AMO even if the calendar is wrong (e.g. 2027 before NSE's list is added).

## Run
```bash
pip install -r requirements.txt
cd trading/algos/NiftyEdgePortfolio
python main.py                      # paper (DRY_RUN) - start before 09:15 each trading day
NEP_LIVE=true python main.py        # LIVE - only after the paper checklist below
```
Credentials come from the environment / `trading/.env` (`ANGELONE_CLIENT_ID`, `ANGELONE_API_KEY`,
`ANGELONE_MPIN`, `ANGELONE_TOTP_SECRET`); Telegram from `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`.

## Rollout
1. Paper: `strangle60` only (default) for 4-6 expiries. Compare paper fills with the 1-min closes.
2. Live `strangle60` 1 lot. Then enable `otm4_1day` + `btst9` (paper 2 weeks, then live).
3. Enable `st10` last (largest drawdown; flatten it before Budget / RBI / election results).
4. Turn `MANUAL_GUARD["auto_exit"]` on only when no other algo trades NIFTY options on this
   Angel One account (it would treat their positions as manual trades).
5. Switch off `Vwap_Algo_Nifty_hedge` / `DoubleStraddelAlgo` on the same capital first.

## Before live - verify
- `LOT_SIZE` (65) and freeze quantity against the current NSE circular.
- Margin per lot in `STRATEGIES[...]["margin_per_lot"]` with Angel One's margin calculator.
- One DRY_RUN day end to end: entries at 09:20:0x, exits at 15:15:0x, `runtime/journal.csv` rows,
  Telegram alerts, restart mid-day resumes open legs without duplicate orders.
- Risk: `DAILY_LOSS_LIMIT` ₹25k (blocks new entries), `PORTFOLIO_DD_STOP` ₹1.7L (was ₹1.4L; raised 9 Dec 2026 with nifty_btst_option_buy) (flatten + `runtime/HALTED`;
  delete the file by hand to resume).

**Sizing (6 Dec 2026): strangle60 ×1, straddle0920 ×1, otm4_1day ×1, btst9 ×2, st10 ×1, stbt ×1 on ₹20L** (expiry-day margin split between the strangle and the straddle; was strangle60 ×2 from 27 Nov). Real margin is ~₹1.58L per naked short leg per lot (2-lot expiry strangle = ₹6.3L). Worst-case peak ~₹19.8L on Tuesday (strangle60 + straddle0920 + otm4 + both BTST9 sides + st10 + stbt + upsurge), usually ~₹16.6L; the live margin check skips an entry that does not fit. `nifty_btst_option_buy` (9 Dec 2026) adds only premium, ~₹6k per side (both sides ~₹12k).

## Market data (WebSocket first)
- **NIFTY 1-min bars** are built from WebSocket index ticks (`feed.index_bars`); N-min bars are aggregated from them. Saved every minute to `runtime/bars/YYYY-MM-DD.json` and reloaded after a restart.
- **ST10 history** (20 days) is read from those saved bar files; `getCandleData` is used only for days not saved yet (first weeks after deployment) and to backfill minutes missed while the algo was down (at most every 20 s).
- **Option prices**: CE/PE strikes ATM ±2000 of the nearest 2 expiries are pre-subscribed at start-up and at the open (re-centred if NIFTY moves 500+), so chain reads come from the WebSocket; REST quotes only fill gaps.
- Orders, order book, positions and margin are REST by nature.

## Strategy-wise P&L
- `python pnl.py` (today) · `--week` · `--month` · `--all` · `--day YYYY-MM-DD` · `--from/--to` — realised P&L per strategy after charges, from `runtime/journal.csv`, plus the open legs. No broker login needed.
- At the daily shutdown (15:31) `app.log` gets a `[REPORT]` table for today and for the month to date.

## Long legs and the NIFTY future (added 1 Dec 2026)
- Legs carry a `side`. Shorts are opened with SELL and closed with BUY as before; **long legs** (`side="BUY"`, upsurge_*) are opened with BUY and closed with SELL. Their resting broker stop is a STOPLOSS_LIMIT **SELL** below the market, and the intrabar disaster stop fires when LTP <= the level.
- upsurge_ce reads the NIFTY **near-month future** (nearest expiry on/after today, the same roll as the backtest series). At start the engine subscribes it (`[FUT] tracking ...`), 1-min bars are built from ticks (getCandleData NFO fills gaps), saved to `runtime/bars_fut/`, and the previous 10 sessions warm the indicators (saved files first, getCandleData for missing days - first deploy downloads them).
- "Margin" for the buying strategies is the premium paid (~₹16k per lot); 3 lots each ≈ ₹49k per trade. CE and PE never overlapped in the backtest.

## delta12_dte2 — P111-B (added 23 Dec 2026, paper)
Two trading sessions before the nearest weekly expiry (Friday in the Tuesday-expiry era): at the 09:20 close sell the
CE above spot and the PE below spot whose Black-76 delta is nearest 0.12. Stop a leg when its delta (from its own
1-min close, F = spot, trading-time to expiry) reaches 0.25 — checked every minute, overnight included. Expiry-day
15:20 close exits the rest. Tag `NEP_D12`, margin ~₹1.65L per lot.
Research (NIFTY_DTE_EDGE_RESEARCH REGISTRY P111, row B; source: Arun's live "Nifty 2 Days to Expiry 12 Delta
Positional", his version has no stop): Jan 2021 – Dec 2026, 1 lot: +₹1.61L over 310 expiries, t 5.50, every year
positive, worst expiry −₹10.4k, MDD −₹17.9k; NEP + this: return ÷ worst fall 25.7 → 28.2, weekly corr −0.20.
Tuesday-expiry era (Sep 2025 →) is weaker (+₹27.5k on 67 expiries, t 1.34): judge the paper run on it, 3–6 months.
Replay check (`python -m replay.replay --strategies delta12_dte2`, by year): same strike and entry on 99.5% of legs,
same stop decisions on 99.7%; gross ₹1.84L vs ₹2.12L because the replay fills stops one candle later.
Holds Friday → Monday → Tuesday, so it adds to Tuesday margin — keep an eye on the ~₹15L cap.

## ema_rocket — P118 + P122 "EMA Rocket" (added 31 Dec 2026, paper)
NIFTY spot 15-min bars from 09:15, EMA10 and EMA25 of bar closes (continuous across days, warmed from the previous
20 sessions). EMA10 closes above EMA25 (flat) → BUY the monthly CE whose price is nearest ₹100 at once; EMA10 closes
below EMA25 → SELL. A cross on the 15:15-15:29 bar is acted on at the next session's first candle. No stop-loss, no
target (a long option can lose only its premium). Roll: at the session's first candle with ≤ 10 calendar days to the
held expiry, buy the next monthly's ~₹100 CE and sell the held one — the replacement is priced first; if none is
priced the call is kept and the roll retried every 15 min (closed at 15:15 on its expiry day if still unrolled).
Calls only. A fresh start waits for the next bullish cross. Tag `NEP_EMAR`, "margin" = premium (~₹6.5k); keep
~₹1.2L of capital per lot for its drawdowns.
Research (NIFTY_DTE_EDGE_RESEARCH P118/P122/P123; source: Vaibhav, Sahi "Inside the Trade"): Feb 2019 – Nov 2026,
1 lot, after ₹20 + charges + 0.5% slippage: +₹4.41L on 781 trades, t 2.56, every year positive, 27% winners,
MDD −₹69.7k (364-day flat spell in the as-taught version), longest losing streak 22. Lumpy: the best 10 trades are
most of the profit. Puts (P120) and 30/45/60-min candles (P123) are worse; roll at 5 days (video) ₹3.88L.
NEP + this: +₹4.4L, worst fall −₹1.185L → −₹1.193L; weekly corr with NEP 0.14 (0.19 nifty_btst_option_buy, 0.01 upsurge_ce).
Replay check (`replay.replay --strategies ema_rocket`, ICICI spot, 2019-02 → 2026-11): ₹4.31L vs research ₹4.41L,
93% of entries within 2 min of the research entry, 90% of those on the same strike.
Judge the paper run on mechanics (signals, rolls, fills vs the replay of the same days), not on 3 months of P&L.
