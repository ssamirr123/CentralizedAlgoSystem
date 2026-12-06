"""
ETF_Momentum settings.

The strategy rules below are identical to the validated backtests and
deliberately NOT env-configurable -- changing any of them means the live run
no longer matches the backtest it was approved on. Only operational knobs
(capital, timing, mode, which approved rule set) come from env.

Rule sets (ETF_MOMENTUM_RULES):
  v1  original rotation (ETF_Momentum_Test_1.py / research E2): equal 1/N at
      entry, positions never re-sized.
  v2  v1 signal + risk layer (research E14 "group limits + 16% vol target",
      Jan 2021 -> Nov 2026: 23.8% CAGR, max DD -12.9% vs v1 31.7% / -25.5%):
      every holding re-weighted to target each rebalance, any ETF <= 25%,
      International <= 20%, gold+silver <= 25%, exposure scaled so the
      estimated portfolio volatility is <= 16%; the rest is cash meant to be
      parked in LIQUIDBEES.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import time as dtime
from pathlib import Path

ALGO_NAME = "ETF_Momentum"

# ─── Strategy rules (fixed; must match the backtest) ─────────────────────────
N_HOLD = 6
LB = (21, 63, 126, 252)                  # 1M, 3M, 6M, 12M in trading days
WEIGHTS = (0.15, 0.40, 0.30, 0.15)
DMA_PERIOD = 200
MIN_HISTORY = 262                        # 252 + 10 buffer
SL_PCT = 0.15                            # sell if price <= entry * 0.85
TRAIL_PCT = 0.20                         # sell if price <= peak * 0.80
LIQUID_RATE = 0.05                       # p.a. on idle cash

# ─── v2 risk layer (research E14 / E15; must match the backtest) ─────────────
MAX_WEIGHT = 0.25                        # any single ETF, fraction of portfolio value
GROUP_CAPS = {"International": 0.20, "Gold_Silver": 0.25}   # whole group, fraction of value
VOL_TARGET = 0.16                        # annualised; exposure scaled down above this
VOL_LOOKBACK = 63                        # trading days of daily returns
VOL_MIN_OBS = 40                         # fewer returns -> fallback volatility
VOL_FALLBACK = 0.20                      # used when an ETF's volatility can't be estimated
REWEIGHT_BAND = 0.02                     # skip trims/top-ups smaller than 2% of portfolio value
LIQUID_PARK_SYMBOL = "LIQUIDBEES"        # where uninvested cash is meant to sit (pledgeable, cash-equivalent)
RULE_SETS = ("v1", "v2")

# ─── C54 universe (NSE symbol, category) ─────────────────────────────────────
UNIVERSE: tuple[tuple[str, str], ...] = (
    ("NIFTYBEES", "Broad_Equity"), ("JUNIORBEES", "Broad_Equity"), ("MID150BEES", "Broad_Equity"),
    ("MIDSELIETF", "Broad_Equity"), ("MONIFTY500", "Broad_Equity"), ("HDFCSML250", "Broad_Equity"),
    ("MOM100", "Broad_Equity"),
    ("BANKBEES", "Banking_Finance"), ("PSUBNKBEES", "Banking_Finance"),
    ("PVTBANIETF", "Banking_Finance"), ("FINIETF", "Banking_Finance"),
    ("ITBEES", "Sector"), ("PHARMABEES", "Sector"), ("AUTOBEES", "Sector"), ("CONSUMBEES", "Sector"),
    ("CONSUMER", "Sector"), ("FMCGIETF", "Sector"), ("CHEMICAL", "Sector"), ("METALIETF", "Sector"),
    ("OILIETF", "Sector"), ("COMMOIETF", "Sector"), ("INFRAIETF", "Sector"), ("CPSEETF", "Sector"),
    ("ICICIB22", "Sector"), ("MOCAPITAL", "Sector"), ("MODEFENCE", "Sector"), ("MOREALTY", "Sector"),
    ("MOTOUR", "Sector"), ("GROWWPOWER", "Sector"), ("GROWWRAIL", "Sector"), ("GROWWHOSPI", "Sector"),
    ("DIVOPPBEES", "Thematic"), ("EVINDIA", "Thematic"), ("INTERNET", "Thematic"), ("MNC", "Thematic"),
    ("SELECTIPO", "Thematic"), ("TOP10ADD", "Thematic"),
    ("LOWVOLIETF", "Factor"), ("NV20IETF", "Factor"), ("QUAL30IETF", "Factor"), ("NIFTYQLITY", "Factor"),
    ("MONQ50", "International"), ("HDFCGROWTH", "Factor"), ("MOM50", "Factor"), ("MOMENTUM50", "Factor"),
    ("MOVALUE", "Factor"),
    ("MON100", "International"), ("MAFANG", "International"), ("HNGSNGBEES", "International"),
    ("GOLDBEES", "Gold_Silver"), ("SILVERBEES", "Gold_Silver"),
    ("LTGILTBEES", "Bonds"), ("EBBETF0430", "Bonds"), ("GILT5YBEES", "Bonds"),
)
CATEGORY = dict(UNIVERSE)

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def _parse_hhmm(raw: str) -> dtime:
    hh, mm = raw.strip().split(":")
    return dtime(int(hh), int(mm))


@dataclass(frozen=True)
class EtfMomentumConfig:
    # Only "paper" is implemented: fills are simulated at the rebalance-day close.
    mode: str = field(default_factory=lambda: os.environ.get("ETF_MOMENTUM_MODE", "paper").strip().lower())
    # Approved rule set: "v2" (risk layer, default) or "v1" (original rotation).
    rules: str = field(default_factory=lambda: os.environ.get("ETF_MOMENTUM_RULES", "v2").strip().lower())
    initial_capital: float = field(
        default_factory=lambda: float(os.environ.get("ETF_MOMENTUM_CAPITAL", "1000000"))
    )
    # IST. Today's daily bar only counts as a final close after this time;
    # before it, the latest completed session is the previous one. The
    # rebalance always uses the first trading day's close, so it runs
    # either that evening (box up 24/7) or the next morning (the 09:00-15:27
    # EventBridge schedule stops algos before the close).
    close_final_time: dtime = field(
        default_factory=lambda: _parse_hhmm(os.environ.get("ETF_MOMENTUM_CLOSE_FINAL_TIME", "16:00"))
    )
    first_check_time: dtime = dtime(9, 5)
    # true -> a fresh portfolio rebalances on the next trading day instead of
    # waiting for the first trading day of next month.
    start_now: bool = field(
        default_factory=lambda: os.environ.get("ETF_MOMENTUM_START_NOW", "false").strip().lower()
        in ("1", "true", "yes", "on")
    )
    history_calendar_days: int = 450     # ~300 trading rows: covers MIN_HISTORY + DMA
    loop_interval_seconds: float = 30.0
    price_refresh_minutes: int = 15
    rebalance_retry_minutes: int = 15
    state_file: Path = field(default_factory=lambda: DATA_DIR / f"{ALGO_NAME}.portfolio.json")


def load_strategy_config() -> EtfMomentumConfig:
    return EtfMomentumConfig()
