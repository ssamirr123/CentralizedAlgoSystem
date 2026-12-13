"""Closed trades -> runtime/journal.csv, and the strategy P&L summary (same table as NEP's [REPORT])."""
from __future__ import annotations

import csv
import os

import config

COLS = ["strategy", "symbol", "dir", "qty", "entry_dt", "entry", "exit_dt", "exit", "why", "gross_rs", "charges_rs", "net_rs"]


def charges(price: float, side: str) -> float:
    """MCX futures charges for one order of LOTS lots (brokerage 20, exchange 0.0021%, SEBI, CTT 0.01% on sells, stamp 0.002% on buys, GST)."""
    val = price * config.MULT * config.LOTS; fees = val * 0.000021 + val * 1e-6
    return 20 + fees + (val * 0.0001 if side == "S" else val * 0.00002) + 0.18 * (20 + fees)


def record(symbol: str, ev: dict, exit_dt: str):
    d = ev["dir"]; qty = config.LOTS * config.MULT
    gross = (ev["price"] - ev["entry"]) * d * qty
    ch = charges(ev["entry"], "B" if d == 1 else "S") + charges(ev["price"], "S" if d == 1 else "B")
    os.makedirs(config.RUNTIME_DIR, exist_ok=True)
    new = not os.path.exists(config.JOURNAL_FILE)
    with open(config.JOURNAL_FILE, "a", newline="") as fh:
        w = csv.writer(fh)
        if new: w.writerow(COLS)
        w.writerow(["gold_trend", symbol, d, qty, ev["entry_ts"], ev["entry"], exit_dt, round(ev["price"], 2), ev["why"],
                    round(gross, 2), round(ch, 2), round(gross - ch, 2)])
    return gross - ch


def summary(frm: str | None = None, to: str | None = None) -> dict:
    out = {"trades": 0, "wins": 0, "gross": 0.0, "charges": 0.0, "net": 0.0}
    if not os.path.exists(config.JOURNAL_FILE):
        return out
    with open(config.JOURNAL_FILE) as fh:
        for r in csv.DictReader(fh):
            d = r["exit_dt"][:10]
            if (frm and d < frm) or (to and d > to):
                continue
            n = float(r["net_rs"] or 0)
            out["trades"] += 1; out["wins"] += n > 0
            out["gross"] += float(r["gross_rs"] or 0); out["charges"] += float(r["charges_rs"] or 0); out["net"] += n
    return out


def format_summary(s: dict, title: str) -> str:
    win = 100 * s["wins"] / s["trades"] if s["trades"] else 0
    return (f"{title}\n  {'strategy':<12}{'trades':>7}{'win%':>7}{'gross':>12}{'charges':>10}{'net':>12}\n"
            f"  {'gold_trend':<12}{s['trades']:>7}{win:>6.0f}%{s['gross']:>12,.0f}{s['charges']:>10,.0f}{s['net']:>12,.0f}")
