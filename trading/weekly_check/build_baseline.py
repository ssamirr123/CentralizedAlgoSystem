#!/usr/bin/env python3
"""Build weekly_check/baseline.json from the backtest / live-code-replay trade lists (run on the Mac, where the
research results live; commit the JSON so the server can use it).

  python3 -m trading.weekly_check.build_baseline --vault "/Users/samirkuila/Trading Strategy/Obsidian"

Per sleeve, PER LOT, net of charges, weeks ending Friday (weeks with no trades count as 0):
  p5 / p10 / p50 / p90 / min / mean weekly net, mean and p90 closed rows (legs) per week, max drawdown.
Sources:
  NiftyEdgePortfolio  NIFTY/NIFTY_DTE_EDGE_RESEARCH/results/NEP_full_v5/trades.csv  (all 9 sleeves, net, lots)
  SensexEdgePortfolio trading/algos/SensexEdgePortfolio/tools/out/sep_full_{a,b}.csv (live-code replay; net
                      = points x 20 - approx. BSE option charges)
  MCX_Gold_Trend      COMMODITY/MCX_C5_RESEARCH/results/m6_GOLDM_W3.csv (600 trades = live-code replay, 1 lot)
  MCX_Gold_Straddle   COMMODITY/MCX_C5_RESEARCH/results/M14/M14_A_days.csv (M14 A backtest, 1 lot; one row per evening,
                      counted as its 2 legs so the weekly leg count matches the journal); crude_straddle from
                      results/M17/M17_CRUDEOIL_days.csv (M17, Jan 2021 - Nov 2026) the same way
NiftyPositionTrade trades a few times a year: no weekly baseline (health checks only).
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = HERE / "baseline.json"
SEP_LOT = 20
SEP_SHORT = {"strangle100_dte1", "straddle_dte1", "dte1_short"}


def bse_option_charges(price, qty, side):
    """One order: brokerage 20, exchange ~0.0325%, SEBI, STT 0.15% on sells (2026), stamp 0.003% on buys, GST."""
    prem = price * qty
    exch = prem * 0.000325; sebi = prem * 1e-6
    stt = prem * 0.0015 if side == "S" else 0.0
    stamp = prem * 0.00003 if side == "B" else 0.0
    return 20 + exch + sebi + stt + stamp + 0.18 * (20 + exch + sebi)


def weekly_stats(df: pd.DataFrame) -> dict:
    """df: columns exit_date (date-like), net_per_lot. One row per closed leg / trade."""
    d = pd.to_datetime(df["exit_date"])
    s = pd.Series(df["net_per_lot"].values, index=d)
    wk_net = s.resample("W-FRI").sum()
    wk_n = s.resample("W-FRI").count().reindex(wk_net.index, fill_value=0)
    daily = s.groupby(s.index.normalize()).sum().sort_index().cumsum()
    mdd = float((daily - daily.cummax()).min()) if len(daily) else 0.0
    q = lambda p: round(float(np.percentile(wk_net.values, p)), 0)
    return {"weeks": int(len(wk_net)), "from": str(wk_net.index.min().date()), "to": str(wk_net.index.max().date()),
            "p5": q(5), "p10": q(10), "p50": q(50), "p90": q(90), "min": round(float(wk_net.min()), 0),
            "mean": round(float(wk_net.mean()), 0), "trades_mean": round(float(wk_n.mean()), 2),
            "trades_p90": round(float(np.percentile(wk_n.values, 90)), 1), "mdd": round(mdd, 0)}


def nep(vault: Path) -> dict:
    t = pd.read_csv(vault / "NIFTY/NIFTY_DTE_EDGE_RESEARCH/results/NEP_full_v5/trades.csv")
    t["net_per_lot"] = t["net"] / t["lots"].clip(lower=1)
    return {f"NiftyEdgePortfolio/{k}": weekly_stats(g) for k, g in t.groupby("strategy")}


def sep() -> dict:
    out = REPO / "trading/algos/SensexEdgePortfolio/tools/out"
    t = pd.concat([pd.read_csv(out / f) for f in ("sep_full_a.csv", "sep_full_b.csv") if (out / f).exists()])
    t = t.drop_duplicates(["strategy", "entry_date", "entry_time", "strike", "leg"])
    short = t.strategy.isin(SEP_SHORT)
    pts = np.where(short, t.entry - t.exit, t.exit - t.entry)
    ch = [bse_option_charges(e, SEP_LOT, "S" if s else "B") + bse_option_charges(x, SEP_LOT, "B" if s else "S")
          for e, x, s in zip(t.entry, t.exit, short)]
    t["net_per_lot"] = pts * SEP_LOT - np.array(ch)
    return {f"SensexEdgePortfolio/{k}": weekly_stats(g) for k, g in t.groupby("strategy")}


def gold(vault: Path) -> dict:
    t = pd.read_csv(vault / "COMMODITY/MCX_C5_RESEARCH/results/m6_GOLDM_W3.csv")
    t["exit_date"] = t["exit_ts"].str.slice(0, 10)
    t["net_per_lot"] = t["net"]
    return {"MCX_Gold_Trend/gold_trend": weekly_stats(t)}


def gold_straddle(vault: Path) -> dict:
    out = {}
    for strat, rel in (("gold_straddle", "M14/M14_A_days.csv"), ("crude_straddle", "M17/M17_CRUDEOIL_days.csv")):
        f = vault / "COMMODITY/MCX_C5_RESEARCH/results" / rel
        if f.exists():
            t = pd.read_csv(f)
            legs = pd.DataFrame({"exit_date": list(t["day"]) * 2, "net_per_lot": list(t["net"] / 2) * 2})   # 2 legs per evening
            out[f"MCX_Gold_Straddle/{strat}"] = weekly_stats(legs)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", default=os.environ.get("OBSIDIAN_VAULT", "/Users/samirkuila/Trading Strategy/Obsidian"))
    a = ap.parse_args()
    v = Path(a.vault)
    sleeves = {**nep(v), **sep(), **gold(v), **gold_straddle(v)}
    json.dump({"built": str(date.today()), "unit": "Rs per lot per week, net of charges", "sleeves": sleeves},
              open(OUT, "w"), indent=1)
    for k, s in sleeves.items():
        print(f"{k:<42} weeks {s['weeks']:>4}  p10 {s['p10']:>8,.0f}  p50 {s['p50']:>7,.0f}  p90 {s['p90']:>8,.0f}  "
              f"min {s['min']:>9,.0f}  trades/wk {s['trades_mean']:>5}  MDD {s['mdd']:>9,.0f}")
    print(f"-> {OUT}")


if __name__ == "__main__":
    main()
