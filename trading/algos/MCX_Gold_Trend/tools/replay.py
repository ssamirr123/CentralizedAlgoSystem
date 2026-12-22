"""
Replay MCX_Gold_Trend's core.py over historical GOLDM (or SILVERM: --mult 5) 1-minute futures and compare
with the research backtest (M6 W3).

usage: python3 -m trading.algos.MCX_Gold_Trend.tools.replay --data "<.../GOLDM_Options_&_Futures_Data>" \
           [--compare "<.../results/m6_GOLDM_W3.csv>"] [--out trades.csv]
"""
from __future__ import annotations

import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import GoldTrendCore  # noqa: E402


def load_continuous(data_dir: str) -> pd.DataFrame:
    """Front-month continuous 1-minute series, additively back-adjusted at each contract switch (as the backtest)."""
    f = pd.read_csv(glob.glob(os.path.join(data_dir, "*_FUT_Continuous.csv"))[0])
    f["ts"] = pd.to_datetime(f.Date + " " + f.Time, format="%d/%m/%Y %H:%M:%S")
    f = f.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    O, H, L, C = (f[c].values.astype(float) for c in ("Open", "High", "Low", "Close"))
    E = f.Expiry.astype(str).values; n = len(f)
    gaps = np.zeros(n)
    for i in np.where(E[1:] != E[:-1])[0] + 1:
        p = os.path.join(data_dir, "FUT", f"{E[i]}_FUT.csv"); g = None
        if os.path.exists(p):
            x = pd.read_csv(p); x["ts"] = pd.to_datetime(x.Date + " " + x.Time, format="%d/%m/%Y %H:%M:%S")
            y = x[x.ts <= f.ts.iloc[i - 1]].sort_values("ts")
            if len(y): g = float(y.Close.iloc[-1]) - C[i - 1]
        if g is None: g = O[i] - C[i - 1]
        gaps[i - 1] = g
    off = np.cumsum(gaps[::-1])[::-1]
    f["O"], f["H"], f["L"], f["C"], f["off"] = O + off, H + off, L + off, C + off, off
    return f


def replay(f: pd.DataFrame) -> pd.DataFrame:
    core = GoldTrendCore(); rows = []; prev_ts = None
    for ts, o, h, l, c in zip(np.array(f.ts.dt.to_pydatetime()), f.O.values, f.H.values, f.L.values, f.C.values):
        for e in core.on_bar(ts, o, h, l, c):
            if e["type"] == "EXIT":
                rows.append(dict(dir=e["dir"], entry=e["entry"], exit=e["price"], why=e["why"], R=e["R"], k=e["k"],
                                 entry_ts=e["entry_ts"], exit_ts=(prev_ts if e["at_prev_bar"] else ts).isoformat()))
        prev_ts = ts
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--data", required=True); ap.add_argument("--compare"); ap.add_argument("--out")
    ap.add_argument("--mult", type=float, default=10.0, help="Rs per point per lot: GOLDM 10, SILVERM 5")
    a = ap.parse_args()
    T = replay(load_continuous(a.data))
    T["pts"] = (T.exit - T.entry) * T.dir
    print(f"[REPLAY] {len(T)} trades, points {T.pts.sum():,.0f}, x{a.mult:g} = Rs{T.pts.sum() * a.mult:,.0f} before charges")
    if a.out: T.to_csv(a.out, index=False)
    if a.compare:
        B = pd.read_csv(a.compare)
        B["entry_ts"] = pd.to_datetime(B.entry_ts).dt.strftime("%Y-%m-%dT%H:%M:%S"); B["exit_ts"] = pd.to_datetime(B.exit_ts).dt.strftime("%Y-%m-%dT%H:%M:%S")
        k = ["entry_ts", "dir"]
        m = T.merge(B[k + ["entry", "exit", "why", "exit_ts"]], on=k, how="outer", suffixes=("", "_bt"), indicator=True)
        both = m[m._merge == "both"]
        same = ((both.entry - both.entry_bt).abs() < 1e-6) & ((both.exit - both.exit_bt).abs() < 1e-6) & (both.exit_ts == both.exit_ts_bt)
        print(f"[COMPARE] replay {len(T)} vs backtest {len(B)} trades | matched {len(both)} | identical {int(same.sum())} | "
              f"replay-only {int((m._merge == 'left_only').sum())} | backtest-only {int((m._merge == 'right_only').sum())}")
        bad = both[~same].head(5)
        if len(bad): print(bad[["entry_ts", "dir", "entry", "entry_bt", "exit", "exit_bt", "exit_ts", "exit_ts_bt", "why", "why_bt"]].to_string())
        for side in ("left_only", "right_only"):
            x = m[m._merge == side].head(3)
            if len(x): print(side, x[["entry_ts", "dir", "entry", "entry_bt"]].to_string())


if __name__ == "__main__":
    main()
