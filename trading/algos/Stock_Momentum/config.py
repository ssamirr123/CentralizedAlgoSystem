"""
Stock_Momentum settings.

The strategy rules below match the research backtest (STOCKS_RESEARCH S5 / S5d,
Jan 2016 -> Dec 2026, Rs10L: 25 stocks + NIFTY 500 200-DMA filter + 30% GOLDBEES
= 23.3% CAGR, max drawdown -15.4%, before tax; survivorship-biased universe) and
are deliberately NOT env-configurable -- changing any of them means the live run
no longer matches the backtest it was approved on. Only operational knobs
(capital, timing, mode) come from env.

Rules
  * Universe: NIFTY 500 constituents (universe.csv, refresh with
    `python3 -m trading.algos.Stock_Momentum.refresh_universe`).
  * Score = 0.15 x 1M + 0.40 x 3M + 0.30 x 6M + 0.15 x 12M return (same as ETF_Momentum).
  * Eligible: >= 262 sessions of history, close > 200-day SMA, median daily
    traded value (close x volume) over 60 sessions >= Rs10 cr.
  * Hold the top 25 at equal weight of the stock sleeve; keep a holding while it
    stays eligible and ranked <= 37 (buffer); refill to 25 from the top.
  * Market filter: NIFTY 500 index (^CRSLDX) close < its 200-day SMA on the
    rebalance day -> sell every stock, stock sleeve sits in cash (liquid).
  * Gold sleeve: 30% of portfolio value in GOLDBEES, brought back to 30% each
    month (only if off by more than 2% of value).
  * Monthly, on the first trading day's close (as ETF_Momentum).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import time as dtime
from pathlib import Path

ALGO_NAME = "Stock_Momentum"

# ─── Strategy rules (fixed; must match the backtest) ─────────────────────────
N_HOLD = 25
KEEP_RANK = 37                           # buffer: keep while rank <= 37 (1.5 x N_HOLD)
LB = (21, 63, 126, 252)                  # 1M, 3M, 6M, 12M in trading days
WEIGHTS = (0.15, 0.40, 0.30, 0.15)
DMA_PERIOD = 200
MIN_HISTORY = 262
LIQ_LOOKBACK = 60                        # sessions for the traded-value median
LIQ_MIN_OBS = 40
MIN_TRADED_VALUE = 1e8                   # Rs10 crore a day (median close x volume)
MARKET_INDEX = "^CRSLDX"                 # NIFTY 500 index on Yahoo
GOLD_SYMBOL = "GOLDBEES"
GOLD_WEIGHT = 0.30
STOCK_WEIGHT = 1.0 - GOLD_WEIGHT
GOLD_BAND = 0.02                         # skip gold trims/top-ups smaller than 2% of portfolio value
CASH_RATE = 0.06                         # p.a. on idle cash (liquid fund)
JUMP_DOWN, JUMP_UP = -0.45, 0.80         # one-day moves treated as missed splits/bonuses (as the backtest)

# ─── Paper costs (delivery, per order; as the backtest) ──────────────────────
STT = 0.001                              # buy and sell
STAMP_BUY = 0.00015
EXCHANGE = 0.0000297
SEBI = 0.000001
GST = 0.18
DP_PER_SELL = 15.93                      # per stock sold
SLIPPAGE = 0.001                         # each side

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
UNIVERSE_FILE = Path(__file__).resolve().parent / "universe.csv"


def _parse_hhmm(raw: str) -> dtime:
    hh, mm = raw.strip().split(":")
    return dtime(int(hh), int(mm))


@dataclass(frozen=True)
class StockMomentumConfig:
    # Only "paper" is implemented: fills are simulated at the rebalance-day close.
    mode: str = field(default_factory=lambda: os.environ.get("STOCK_MOMENTUM_MODE", "paper").strip().lower())
    initial_capital: float = field(
        default_factory=lambda: float(os.environ.get("STOCK_MOMENTUM_CAPITAL", "1000000"))
    )
    close_final_time: dtime = field(
        default_factory=lambda: _parse_hhmm(os.environ.get("STOCK_MOMENTUM_CLOSE_FINAL_TIME", "16:00"))
    )
    first_check_time: dtime = dtime(9, 5)
    start_now: bool = field(
        default_factory=lambda: os.environ.get("STOCK_MOMENTUM_START_NOW", "false").strip().lower()
        in ("1", "true", "yes", "on")
    )
    history_calendar_days: int = 450     # ~300 sessions: covers MIN_HISTORY + DMA
    loop_interval_seconds: float = 30.0
    price_refresh_minutes: int = 15
    rebalance_retry_minutes: int = 15
    state_file: Path = field(default_factory=lambda: DATA_DIR / f"{ALGO_NAME}.portfolio.json")


def load_strategy_config() -> StockMomentumConfig:
    return StockMomentumConfig()


def load_universe(path: Path = UNIVERSE_FILE) -> list[tuple[str, str]]:
    """[(symbol, sector)] from universe.csv (columns: symbol,name,sector)."""
    import csv

    with open(path, newline="", encoding="utf-8") as fh:
        return [(r["symbol"].strip(), (r.get("sector") or "Unknown").strip()) for r in csv.DictReader(fh)
                if r.get("symbol")]
