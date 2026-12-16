"""Closed condors -> runtime/journal.csv, and the P&L summary (same table layout as NEP's [REPORT])."""
from __future__ import annotations

import csv
import json
import os

import config

COLS = ["strategy", "dir", "expiry", "k", "entry_dt", "entry_debit", "exit_dt", "exit_value", "why",
        "gross_rs", "charges_rs", "net_rs", "legs"]


def order_charges(price: float, side: str, day: str) -> float:
    """NSE index-option charges for one order of LOTS lots: brokerage 20, exchange, SEBI, STT on sells, stamp on buys, GST."""
    prem = price * config.LOT_SIZE * config.LOTS
    new = day >= "2024-10-01"
    exch = prem * (0.0003503 if new else 0.000495); sebi = prem * 1e-6
    stt = prem * (0.0015 if day >= "2026-04-01" else (0.001 if new else 0.000625)) if side == "S" else 0.0
    stamp = prem * 0.00003 if side == "B" else 0.0
    return 20 + exch + sebi + stt + stamp + 0.18 * (20 + exch + sebi)


def fill(ltp: float, side: str) -> float:
    """Paper fill with the backtest's slippage: buy above, sell below the last price."""
    s = config.PAPER_SLIPPAGE_PCT / 100.0
    return ltp * (1 + s) if side == "B" else max(0.0, ltp * (1 - s))


def record(pos: dict, exit_px: dict, exit_dt: str, why: str) -> float:
    """pos legs [[strike, opt, side(+1 buy/-1 sell), entry_fill]]; exit_px {(strike,opt): exit fill}. Returns net Rs."""
    qty = config.LOT_SIZE * config.LOTS
    gross = ch = 0.0; legs = []; exit_val = 0.0
    for s, o, sd, ep in pos["legs"]:
        xp = exit_px[(int(s), o)]
        gross += sd * (xp - ep) * qty; exit_val += sd * xp
        ch += order_charges(ep, "B" if sd == 1 else "S", pos["entry_date"]) + order_charges(xp, "S" if sd == 1 else "B", exit_dt[:10])
        legs.append([s, o, sd, round(ep, 2), round(xp, 2)])
    os.makedirs(config.RUNTIME_DIR, exist_ok=True)
    new = not os.path.exists(config.JOURNAL_FILE)
    with open(config.JOURNAL_FILE, "a", newline="") as fh:
        w = csv.writer(fh)
        if new: w.writerow(COLS)
        w.writerow(["npt_condor", "CALL" if pos["dir"] == 1 else "PUT", pos["expiry"], pos["k"], pos["entry_date"], pos["debit"],
                    exit_dt, round(exit_val, 2), why, round(gross, 2), round(ch, 2), round(gross - ch, 2), json.dumps(legs)])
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
            f"  {'npt_condor':<12}{s['trades']:>7}{win:>6.0f}%{s['gross']:>12,.0f}{s['charges']:>10,.0f}{s['net']:>12,.0f}")
