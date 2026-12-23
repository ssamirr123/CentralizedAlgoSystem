# SensexEdgePortfolio (SEP)

SENSEX option strategies, run as their **own process** on the **same engine** as
NiftyEdgePortfolio (NEP). SEP has only its own `config.py` and `strategies/`; the
engine, broker/orders, feed, risk guard, journal, state and replay code are imported
from `../NiftyEdgePortfolio` (`_paths.setup()` puts SEP first, then NEP, on `sys.path`).

**Paper by default.** Real orders only with `SEP_LIVE=true`. `NEP_LIVE` does not switch SEP
live and `SEP_LIVE` does not switch NEP live.

| Plug-in | Rules (exactly as backtested) | Lots | Status |
|---|---|---|---|
| `strangle100_dte1` | Session before the SENSEX weekly expiry. 13:14 close: ATM = spot rounded to 100. 13:15 close: CE ≥ ATM and PE ≤ ATM (within ±5000) with premium nearest ₹100 among strikes that traded recently; skip if a leg is > 30% off. Sell both. SL per leg: 1-min close ≥ 1.5× entry, overnight included. Exit expiry day 15:15. | 1 | **paper** |
| `straddle_dte1` | Same timing, ATM CE + ATM PE, SL 2× per leg. | 1 | disabled until `strangle100_dte1` has held up live |
| `btst150` | Every session (nearest weekly; next weekly on expiry day). 09:20 close: arm the CE and the PE whose premium is nearest ₹150, only if within ₹120–180. BUY a side when its 1-min close ≥ 1.5× the 09:20 premium (09:21–15:25, once per side per day). Stop: 1-min close ≤ 0.5× entry, overnight included. Exit next session 09:24 close (= 09:25 open). No target. | 1 | **paper** (P64 narrow fail - paper ~3 months) |
| `expiry_adjust` | SENSEX **expiry day**. 09:22 close: sell ATM CE + ATM PE. Core leg: close ≤ 0.5× entry → buy back and sell a fresh ATM leg on the same side; close ≥ 1.6× entry → buy back and sell the opposite side at the strike priced nearest ₹100 (adjustment: stop 1.5×, no target; its stop adds another adjustment on its opposite side). No new legs after 15:00; exit 15:15. At most 2 legs open. | 1 | **paper** (P105 PASS, added 23 Dec 2026) |

Research: `Obsidian/SENSEX/SENSEX_RESEARCH` REGISTRY **P60** (168-rule grid; pick E1_1315_100_SL1.5 =
₹1.14L/lot Aug 2023–Dec 2026, MDD −₹10.8k, 81% winning expiries; fresh Aug–Dec 2026 +₹6.4k) and **P61**
(no hedge/stop variant beat the plain rules on return/drawdown). Daily correlation with NEP ≈ −0.05.
`btst150`: `Obsidian/NIFTY/NIFTY_DTE_EDGE_RESEARCH` REGISTRY **P64** (Sanket's NIFTY BTST rules, P63, moved to SENSEX at ₹150):
+₹1.79L/lot Aug 2023–Dec 2026, 603 trades, win 38%, MDD −₹36.4k, every year positive, but t 1.83 (needed 2) on 3.3 years;
holding overnight is the edge (same entries closed 15:20: +₹26k). Weekly correlation with NIFTY's P63 version 0.77.
`expiry_adjust`: `Obsidian/SENSEX/SENSEX_RESEARCH` REGISTRY **P105** (Arun's blog): +₹2.62L/lot over 175 expiries Aug 2023–Dec 2026,
t 3.64, win 69%, MDD −₹22.2k, every year positive, +₹2.24L at 1% slippage; ~8 legs a day. Without the re-entries/adjustments the same straddle made ₹53k.

## Risk
- `DAILY_LOSS_LIMIT` ₹25k applies to the **combined** day P&L of SEP + NEP. Each algo writes
  `runtime/day_pnl.json` every minute and adds its peer's (fresh, same-day) file before checking the limit.
  Both algos must run on the same machine for this to work (else each checks only itself).
- `PORTFOLIO_DD_STOP` ₹1.04L = 1.5 × (strangle MDD ₹10.8k + btst150 MDD ₹36.4k + expiry_adjust MDD ₹22.2k): SEP flattens and writes `runtime/HALTED`
  (₹16k with the strangle alone, ₹70k before expiry_adjust was added on 23 Dec 2026).
- Resting broker SL at 2.25× entry protects the overnight short legs if the process dies; `btst150` longs get a resting
  SELL SL at 0.35× entry (plus the same level as an intrabar disaster stop).
- Manual-trade guard judges SENSEX options only (instruments are SENSEX-only); `auto_exit` off.

## Go-live checklist
1. Verify in Angel's scrip master: SENSEX index token `99919000` (BSE), option `name` = `SENSEX`, `exch_seg` = `BFO`, lot 20, freeze qty.
2. Register **SensexEdgePortfolio** in the control centre on the same EC2 as NEP (start ~09:00, like NEP).
3. Paper for 12–15 expiries. Go live (`SEP_LIVE=true`) only if net positive and no expiry lost > ~₹11k.
4. Check the broker margin for a 1-lot naked SENSEX strangle and update `margin_per_lot` (₹3.15L assumed).

## Validation: replay of the live code vs the P60 backtest (Aug 2023 → 3 Dec 2026)
`python tools/replay.py --data "<…>/data/SENSEX_Options_&_Spot_Data" --strategies strangle100_dte1,straddle_dte1 --from 2023-08-01 --out tools/out/replay_trades.csv`

| Strategy | Legs matched | Same strike + entry price | Time exits identical | SL exits |
|---|---|---|---|---|
| strangle100_dte1 | 344 / 344 | 344 / 344 | 191 / 191 | 153 fill 1 min later in replay by design (~3.8 pt/leg) |
| straddle_dte1 | 344 / 344 | 344 / 344 | all | same |

Replay also trades 22 Nov 2024, which the backtest skipped (expiry-day option file missing).

`btst150` (`--strategies btst150 --from 2023-08-01 --full-history`, compared by `p64_replay_compare.py`, same costs):

| | Trades | Net | t | Max DD | By year 2023 / 24 / 25 / 26 |
|---|---|---|---|---|---|
| P64 backtest (first touch, fill at the level, last entry 15:29) | 603 | ₹1.79L | 1.83 | −₹36.4k | 42k / 34k / 59k / 44k |
| Live-code replay (1-min closes, last entry 15:25) | 550 | ₹1.61L | 1.67 | −₹38.2k | 49k / 41k / 45k / 26k |

535 trades on the same day/side (522 same strike); replay entries ~2.3% higher (decided on the close). The 68
backtest-only trades (high touched +50%, close never did) net −₹1.04L, so skipping them mostly offsets the later fills.

## Files
```
config.py          SENSEX overrides on top of NEP's config (inherits orders/retries/Telegram/schedule)
_paths.py          import order: SEP config + strategies, then NEP modules
main.py            entry point (NEP's startup contract, SEP logs in ./logs)
strategies/        dte1_short.py (strangle100_dte1, straddle_dte1), btst150.py (btst150), base.py (re-exports NEP's Strategy)
tools/replay.py    NEP's replay engine with SEP's config
pnl.py             strategy-wise P&L from runtime/journal.csv
```
Shared-code changes made for SEP (NIFTY behaviour unchanged): feed WebSocket exchange types and
live_context strike step from config; BSE exchange rate in `context.charges`; combined daily-loss
check in `risk/guard.py`; replay spot file name from config.

## late_straddle — P104 (added 23 Dec 2026, paper)
SENSEX expiry day only: 12:00 sell the ATM CE + ATM PE (nearest 100 to spot); stop each leg when a 1-min close is
≥ 1.8 × entry (80%); after the first stop the other leg's stop moves to its entry price; exit 15:20. Intraday only.
Research (SENSEX_RESEARCH REGISTRY P104, Aug 2023 – Dec 2026, 1 lot, BSE costs + 1.5 pt): +₹97.8k over 175 expiries,
t 3.09, win 61%, every year positive, MDD −₹15.5k, worst day −₹10.7k; Thursday era +₹39.1k (t 2.28). Added to NEP + SEP
it raised net by ₹0.93L with the worst fall unchanged (correlation ~0).
Replay check (`tools/replay.py --strategies late_straddle`): same strikes and entries as the backtest on all 350 legs;
stop fills one minute later (gross ₹1.29L vs ₹1.37L). Paper 3–6 months before `SEP_LIVE`; tag `SEP_LS12`.
