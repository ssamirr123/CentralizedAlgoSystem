# Stock_Momentum — monthly NIFTY 500 stock momentum + gold sleeve (PAPER)

Holds the top 25 NIFTY 500 stocks by blended momentum (70% of the portfolio)
plus 30% GOLDBEES, rebalanced on the first trading day of each month at the
close, with a NIFTY 500 200-DMA market filter. Same rules as the research
backtest (Obsidian `STOCKS/STOCKS_RESEARCH`, S5 → S5d, `code/s5b_risk_variants.py`):

| Rs10L, Jan 2016 → Dec 2026 | CAGR | Max DD | Worst month |
|---|---|---|---|
| 25 stocks + filter + 30% gold (this algo) | 23.3% | −15.4% | −9.9% |
| unseen half 2022 → 2026 | 24.6% | −14.3% | |
| NIFTY 500 index | 12.3% | −38.3% | |

Caveats: the backtest universe is today's NIFTY 500 (survivorship bias), no
capital-gains tax, and gold's 2025–26 run flatters the gold sleeve. Expect less.

**Paper only.** No broker is connected; fills are simulated at the rebalance-day
close, with delivery charges (STT, stamp, exchange, DP, 0.10% slippage), and
kept in `trading/data/Stock_Momentum.portfolio.json` (git-ignored).
`STOCK_MOMENTUM_MODE` other than `paper` refuses to start.

## Rules (fixed in `config.py`)

| Rule | Value |
|---|---|
| Universe | NIFTY 500 (`universe.csv`; refresh with `refresh_universe`) |
| Score | 0.15×1M + 0.40×3M + 0.30×6M + 0.15×12M return (21/63/126/252 sessions), on split-cleaned closes |
| Eligible | ≥ 262 sessions, close > 200-day SMA, 60-day median traded value ≥ ₹10 cr |
| Holdings | top 25, each 1/25 of the 70% stock sleeve, whole shares; kept positions are not re-sized |
| Keep / exit | keep while eligible and ranked ≤ 37; otherwise sell (`Rotation` / `Ineligible`) |
| Market filter | NIFTY 500 (`^CRSLDX`) close < 200-day SMA → sell all stocks (`MarketFilter`), stock sleeve in cash |
| Gold | GOLDBEES back to 30% of value each month if off by > 2% (`GoldTrim` / `GoldTopUp`) |
| Idle cash | 6% p.a. simple, accrued at rebalances (meant to sit in a liquid fund/LIQUIDBEES) |

A stock whose price is above its slot size (e.g. ₹59k Bosch on a ₹28k slot)
is skipped and its slot stays empty, as in the backtest.

## Schedule

Exactly as ETF_Momentum: heartbeat loop, marks every 15 min in market hours,
rebalance on the first trading day's close (next morning on the 09:00–15:27
EventBridge schedule), catch-up with a WARNING if missed. A fresh ledger waits
for the next month unless `STOCK_MOMENTUM_START_NOW=true`.

The rebalance downloads ~500 symbols from yfinance in batches of 50 (about
1–3 minutes).

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `STOCK_MOMENTUM_MODE` | `paper` | only `paper` is supported |
| `STOCK_MOMENTUM_CAPITAL` | `1000000` | starting capital (₹) for a new ledger |
| `STOCK_MOMENTUM_CLOSE_FINAL_TIME` | `16:00` | IST time after which today's bar is final |
| `STOCK_MOMENTUM_START_NOW` | `false` | new ledger rebalances at the latest close instead of waiting for next month |

## See the portfolio

```bash
python3 -m trading.algos.Stock_Momentum.report          # summary, holdings, last rebalance trades
python3 -m trading.algos.Stock_Momentum.report --all    # every closed trade
python3 -m trading.algos.Stock_Momentum.report --csv out
```

Reset: stop the algo and delete `trading/data/Stock_Momentum.portfolio.json`.

## Run locally

```bash
pip install -r trading/algos/Stock_Momentum/requirements.txt
STOCK_MOMENTUM_START_NOW=true python trading/algos/Stock_Momentum/main.py
```
