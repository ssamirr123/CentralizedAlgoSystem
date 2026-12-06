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

Research: `Obsidian/SENSEX/SENSEX_RESEARCH` REGISTRY **P60** (168-rule grid; pick E1_1315_100_SL1.5 =
₹1.14L/lot Aug 2023–Dec 2026, MDD −₹10.8k, 81% winning expiries; fresh Aug–Dec 2026 +₹6.4k) and **P61**
(no hedge/stop variant beat the plain rules on return/drawdown). Daily correlation with NEP ≈ −0.05.

## Risk
- `DAILY_LOSS_LIMIT` ₹25k applies to the **combined** day P&L of SEP + NEP. Each algo writes
  `runtime/day_pnl.json` every minute and adds its peer's (fresh, same-day) file before checking the limit.
  Both algos must run on the same machine for this to work (else each checks only itself).
- `PORTFOLIO_DD_STOP` ₹16k (1.5× the backtest drawdown): SEP flattens and writes `runtime/HALTED`.
- Resting broker SL at 2.25× entry protects the overnight legs if the process dies.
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

## Files
```
config.py          SENSEX overrides on top of NEP's config (inherits orders/retries/Telegram/schedule)
_paths.py          import order: SEP config + strategies, then NEP modules
main.py            entry point (NEP's startup contract, SEP logs in ./logs)
strategies/        dte1_short.py (strangle100_dte1, straddle_dte1), base.py (re-exports NEP's Strategy)
tools/replay.py    NEP's replay engine with SEP's config
pnl.py             strategy-wise P&L from runtime/journal.csv
```
Shared-code changes made for SEP (NIFTY behaviour unchanged): feed WebSocket exchange types and
live_context strike step from config; BSE exchange rate in `context.charges`; combined daily-loss
check in `risk/guard.py`; replay spot file name from config.
