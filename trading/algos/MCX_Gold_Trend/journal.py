"""Closed trades -> runtime/journal.csv, and the strategy P&L summary (same table as NEP's [REPORT])."""
from __future__ import annotations

import csv
import os

import config

COLS = ["strategy", "symbol", "dir", "qty", "entry_dt", "entry", "exit_dt", "exit", "why", "gross_rs", "charges_rs", "net_rs"]


def charges(price: float, side: str, mult: float | None = None, lots: int | None = None) -> float:
    """MCX futures charges for one order (brokerage 20, exchange 0.0021%, SEBI, CTT 0.01% on sells, stamp 0.002% on buys, GST).
    mult/lots default to Gold's config.MULT / config.LOTS."""
    val = price * (config.MULT if mult is None else mult) * (config.LOTS if lots is None else lots); fees = val * 0.000021 + val * 1e-6
    return 20 + fees + (val * 0.0001 if side == "S" else val * 0.00002) + 0.18 * (20 + fees)


def record(symbol: str, ev: dict, exit_dt: str, strategy: str = "gold_trend", mult: float | None = None, lots: int | None = None):
    mult = config.MULT if mult is None else mult; lots = config.LOTS if lots is None else lots
    d = ev["dir"]; qty = lots * mult
    gross = (ev["price"] - ev["entry"]) * d * qty
    ch = charges(ev["entry"], "B" if d == 1 else "S", mult, lots) + charges(ev["price"], "S" if d == 1 else "B", mult, lots)
    os.makedirs(config.RUNTIME_DIR, exist_ok=True)
    new = not os.path.exists(config.JOURNAL_FILE)
    with open(config.JOURNAL_FILE, "a", newline="") as fh:
        w = csv.writer(fh)
        if new: w.writerow(COLS)
        w.writerow([strategy, symbol, d, qty, ev["entry_ts"], ev["entry"], exit_dt, round(ev["price"], 2), ev["why"],
                    round(gross, 2), round(ch, 2), round(gross - ch, 2)])
    return gross - ch


def _blank():
    return {"trades": 0, "wins": 0, "gross": 0.0, "charges": 0.0, "net": 0.0}


def summary(frm: str | None = None, to: str | None = None, strategy: str | None = None) -> dict:
    """Totals over the journal (optionally one strategy); out["by"] holds the same figures per strategy."""
    out = _blank(); out["by"] = {}
    if not os.path.exists(config.JOURNAL_FILE):
        return out
    with open(config.JOURNAL_FILE) as fh:
        for r in csv.DictReader(fh):
            d = r["exit_dt"][:10]
            if (frm and d < frm) or (to and d > to):
                continue
            st = r.get("strategy") or "gold_trend"
            if strategy and st != strategy:
                continue
            n = float(r["net_rs"] or 0)
            for o in (out, out["by"].setdefault(st, _blank())):
                o["trades"] += 1; o["wins"] += n > 0
                o["gross"] += float(r["gross_rs"] or 0); o["charges"] += float(r["charges_rs"] or 0); o["net"] += n
    return out


def _row(label: str, s: dict) -> str:
    win = 100 * s["wins"] / s["trades"] if s["trades"] else 0
    return f"  {label:<13}{s['trades']:>7}{win:>6.0f}%{s['gross']:>12,.0f}{s['charges']:>10,.0f}{s['net']:>12,.0f}"


def format_summary(s: dict, title: str, strategies=None) -> str:
    """One row per strategy (gold_trend first, plus any in `strategies` with no trades yet) and a TOTAL row when there are several."""
    by = dict(s.get("by") or {})
    names = list(dict.fromkeys(["gold_trend", *(strategies or []), *sorted(by)]))
    lines = [title, f"  {'strategy':<13}{'trades':>7}{'win%':>7}{'gross':>12}{'charges':>10}{'net':>12}"]
    lines += [_row(n, by.get(n, _blank())) for n in names]
    if len(names) > 1:
        lines.append(_row("TOTAL", s))
    return "\n".join(lines)
