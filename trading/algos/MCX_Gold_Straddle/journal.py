"""Closed legs -> runtime/journal.csv with P&L at last price AND at quotes (bid/ask), plus the P&L summary."""
from __future__ import annotations

import csv
import os

import config
from core import leg_pnl

COLS = ["strategy", "symbol", "opt", "strike", "qty", "entry_dt", "entry", "entry_bid", "entry_ask", "exit_dt", "exit", "exit_bid",
        "exit_ask", "why", "gross_rs", "charges_rs", "net_rs", "gross_quotes_rs", "net_quotes_rs", "spread_cost_rs"]


def record(leg: dict) -> dict:
    p = leg_pnl(leg, config.MULT, config.LOTS)
    os.makedirs(config.RUNTIME_DIR, exist_ok=True)
    new = not os.path.exists(config.JOURNAL_FILE)
    with open(config.JOURNAL_FILE, "a", newline="") as fh:
        w = csv.writer(fh)
        if new: w.writerow(COLS)
        w.writerow([config.STRATEGY, leg["symbol"], leg["opt"], leg["strike"], leg["qty"], leg["entry_ts"], leg["entry"],
                    leg.get("entry_bid") or "", leg.get("entry_ask") or "", leg["exit_ts"], leg["exit"], leg.get("exit_bid") or "",
                    leg.get("exit_ask") or "", leg["why"], p["gross_ltp"], p["charges"], p["net_ltp"],
                    "" if p["gross_quotes"] is None else p["gross_quotes"], "" if p["net_quotes"] is None else p["net_quotes"],
                    "" if p["spread_cost"] is None else p["spread_cost"]])
    return p


def rows(frm: str | None = None, to: str | None = None) -> list[dict]:
    if not os.path.exists(config.JOURNAL_FILE):
        return []
    with open(config.JOURNAL_FILE) as fh:
        return [r for r in csv.DictReader(fh) if not ((frm and r["exit_dt"][:10] < frm) or (to and r["exit_dt"][:10] > to))]


def summary(frm: str | None = None, to: str | None = None) -> dict:
    out = {"trades": 0, "wins": 0, "gross": 0.0, "charges": 0.0, "net": 0.0, "net_quotes": 0.0, "quoted": 0}
    for r in rows(frm, to):
        n = float(r["net_rs"] or 0)
        out["trades"] += 1; out["wins"] += n > 0
        out["gross"] += float(r["gross_rs"] or 0); out["charges"] += float(r["charges_rs"] or 0); out["net"] += n
        if r.get("net_quotes_rs"):
            out["net_quotes"] += float(r["net_quotes_rs"]); out["quoted"] += 1
    return out


def format_summary(s: dict, title: str) -> str:
    win = 100 * s["wins"] / s["trades"] if s["trades"] else 0
    lines = [title, f"  {'strategy':<14}{'legs':>6}{'win%':>7}{'gross':>11}{'charges':>10}{'net@ltp':>11}{'net@quotes':>12}",
             f"  {config.STRATEGY:<14}{s['trades']:>6}{win:>6.0f}%{s['gross']:>11,.0f}{s['charges']:>10,.0f}{s['net']:>11,.0f}"
             f"{s['net_quotes']:>12,.0f}" + (f"  ({s['quoted']} legs with quotes)" if s["quoted"] < s["trades"] else "")]
    return "\n".join(lines)
