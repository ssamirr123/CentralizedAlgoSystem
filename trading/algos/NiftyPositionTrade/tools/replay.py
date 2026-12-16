#!/usr/bin/env python3
"""Replay NiftyPositionTrade's core on daily data (also the P83 backtest engine).

  python tools/replay.py --spot <daily or 1-min NIFTY spot csv> --bhav <NIFTY_quarterly_options_daily.csv.gz> \
      --expiries <Expiry_2018to2026.csv> [--from 2019-03-01] [--out trades.csv] [--slip 0.5] [--width 1000] ...

Decision on each day's close; option prices = NSE bhavcopy close (settle price when close is 0/missing).
Costs per leg order: journal.order_charges + slippage (slip % of the price per side).
"""
import argparse
import os
import sys
from datetime import date, timedelta

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
import config  # noqa: E402
import journal  # noqa: E402
from core import CALL, PositionCore  # noqa: E402


def load_spot(path):
    x = pd.read_csv(path)
    if "Time" in x.columns:   # 1-minute file -> daily OHLC
        x = x.groupby("Date").agg(o=("Open", "first"), h=("High", "max"), l=("Low", "min"), c=("Close", "last")).reset_index()
    else:
        x = x.rename(columns={"Open": "o", "High": "h", "Low": "l", "Close": "c"})
    return [(date.fromisoformat(str(r.Date)[:10]), float(r.o), float(r.h), float(r.l), float(r.c)) for r in x.itertuples()]


def run(bars, bhav, expiries, start="2019-03-01", slip=0.5, **kw):
    px_by_day = {}
    for (d, e), g in bhav.groupby(["date", "expiry"]):
        c = g.close.where(g.close > 0, g.settle)
        px_by_day[(d, e)] = dict(zip(zip(g.strike.astype(int), g.type), c.astype(float)))
    core = PositionCore(**kw); core.wait = None; core.post_event = True
    rows = []
    for i in range(1, len(bars)):
        today = bars[i][0]
        if today.isoformat() < start: continue
        nxt = bars[i + 1][0] if i + 1 < len(bars) else today + timedelta(days=3 if today.weekday() == 4 else 1)
        def prices(exp, keys, d=today.isoformat()):
            m = px_by_day.get((d, exp), {}); return {k: m[k] for k in keys if k in m and m[k] > 0}
        for ev in core.step(today, bars[:i + 1], bars[i][4], prices, expiries, nxt):
            if ev["type"] == "ENTRY":
                ev["pos"]["entry_px"] = {f"{s}{o}": p for s, o, sd, p in ev["pos"]["legs"]}
            if ev["type"] == "EXIT":
                p = ev["pos"]; qty = config.LOT_SIZE * config.LOTS; gross = cost = 0.0
                for s, o, sd, ep in p["legs"]:
                    xp = ev["prices"][(int(s), o)]
                    gross += sd * (xp - ep) * qty
                    for prc, side, d in ((ep, "B" if sd == 1 else "S", p["entry_date"]), (xp, "S" if sd == 1 else "B", today.isoformat())):
                        cost += journal.order_charges(prc, side, d) + prc * slip / 100 * qty
                rows.append(dict(entry=p["entry_date"], exit=today.isoformat(), type="CALL" if p["dir"] == CALL else "PUT", k=p["k"],
                                 expiry=p["expiry"], why_in=p["why"], why_out=ev["why"], debit=p["debit"], exit_value=round(ev["value"], 2),
                                 gross=round(gross, 2), costs=round(cost, 2), net=round(gross - cost, 2), entry_spot=p.get("entry_spot"), exit_spot=ev.get("spot")))
    return pd.DataFrame(rows), core


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--spot", required=True); ap.add_argument("--bhav", required=True); ap.add_argument("--expiries", required=True)
    ap.add_argument("--from", dest="start", default="2019-03-01"); ap.add_argument("--out", default="replay_trades.csv")
    ap.add_argument("--slip", type=float, default=0.5); ap.add_argument("--width", type=int, default=1000)
    ap.add_argument("--min-dte", type=int, default=45); ap.add_argument("--target", type=float, default=0.5)
    a = ap.parse_args()
    bars = load_spot(a.spot)
    bhav = pd.read_csv(a.bhav); bhav["expiry"] = bhav.expiry.astype(str)
    exps = sorted(date.fromisoformat(str(x)[:10]) for x in pd.read_csv(a.expiries).iloc[:, 0])
    exps = sorted(set(exps) | {date.fromisoformat(e) for e in bhav.expiry.unique()})
    T, _ = run(bars, bhav, exps, a.start, a.slip, width=a.width, min_dte=a.min_dte, target_frac=a.target)
    T.to_csv(a.out, index=False)
    print(T.to_string(index=False)); print(f"\n{len(T)} trades, net Rs {T.net.sum():,.0f}" if len(T) else "no trades")
