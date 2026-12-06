#!/usr/bin/env python3
"""Readable report of the ETF_Momentum PAPER portfolio (reads trading/data/ETF_Momentum.portfolio.json; no broker, no network).

    python3 -m trading.algos.ETF_Momentum.report              # summary, holdings with stop levels, last rebalance, recent trades
    python3 -m trading.algos.ETF_Momentum.report --all        # every closed trade
    python3 -m trading.algos.ETF_Momentum.report --csv DIR    # also write DIR/holdings.csv and DIR/closed_trades.csv (for the tracker sheet)
    python3 -m trading.algos.ETF_Momentum.report --file PATH  # another ledger file

Stop levels follow the strategy: hard stop = entry x 0.85, trailing stop = peak x 0.80; the higher of the two is the
active exit level. Peaks ratchet only on rebalance days (as in the backtest), so they can lag the true high.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path

try:
    from trading.algos.ETF_Momentum.config import DATA_DIR, N_HOLD, SL_PCT, TRAIL_PCT
except Exception:                                           # run directly from the algo folder
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from trading.algos.ETF_Momentum.config import DATA_DIR, N_HOLD, SL_PCT, TRAIL_PCT

DEFAULT_FILE = DATA_DIR / "ETF_Momentum.portfolio.json"


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text())


def holdings_rows(led: dict) -> list[dict]:
    hs = list(led.get("holdings", {}).values())
    total = led["cash"] + sum(h["qty"] * h["last_price"] for h in hs)
    rows = []
    for h in sorted(hs, key=lambda x: -x["qty"] * x["last_price"]):
        val = h["qty"] * h["last_price"]; cost = h["qty"] * h["entry_price"]
        sl = h["entry_price"] * (1 - SL_PCT); tr = h["peak"] * (1 - TRAIL_PCT); act = max(sl, tr)
        rows.append(dict(symbol=h["symbol"], category=h["category"], qty=h["qty"], entry_date=h["entry_date"],
                         entry_price=round(h["entry_price"], 2), last_price=round(h["last_price"], 2), value=round(val),
                         weight_pct=round(val / total * 100, 1) if total else 0.0, pnl=round(val - cost),
                         pnl_pct=round((h["last_price"] / h["entry_price"] - 1) * 100, 1), peak=round(h["peak"], 2),
                         stop_level=round(sl, 2), trail_level=round(tr, 2),
                         exit_level=round(act, 2), exit_type="SL" if sl >= tr else "Trail",
                         room_to_exit_pct=round((h["last_price"] / act - 1) * 100, 1)))
    return rows


def summary(led: dict) -> dict:
    hs = led.get("holdings", {}).values(); allt = led.get("closed_trades", [])
    ct = [t for t in allt if t.get("exit_reason") != "Trim"]        # v2 partial sells counted separately
    hv = sum(h["qty"] * h["last_price"] for h in hs); total = led["cash"] + hv
    realised = sum(t["pnl_inr"] for t in allt); unreal = sum(h["qty"] * (h["last_price"] - h["entry_price"]) for h in hs)
    return dict(initial_capital=led["initial_capital"], total_value=round(total), cash=round(led["cash"]),
                holdings_value=round(hv), return_pct=round((total / led["initial_capital"] - 1) * 100, 2),
                realised=round(realised), unrealised=round(unreal), positions=len(led.get("holdings", {})), slots=N_HOLD,
                closed_trades=len(ct), trims=len(allt) - len(ct), win_pct=round(sum(t["pnl_inr"] > 0 for t in ct) / len(ct) * 100, 1) if ct else None,
                last_rebalance=led.get("last_rebalance"))


def last_rebalance_orders(led: dict) -> list[str]:
    d = led.get("last_rebalance")
    if not d:
        return []
    out = [f"SELL {t['symbol']:<11} {t['qty']:>6} @ {t['exit_price']:.2f}  ({t['exit_reason']}, P&L {t['pnl_inr']:,.0f})"
           for t in led.get("closed_trades", []) if t["exit_date"] == d]
    out += [f"BUY  {h['symbol']:<11} {h['qty']:>6} @ {h['entry_price']:.2f}"
            for h in led.get("holdings", {}).values() if h["entry_date"] == d]
    return out


def _table(rows: list[dict], cols: list[str]) -> str:
    if not rows:
        return "  (none)"
    w = {c: max(len(c), *(len(f"{r[c]:,}" if isinstance(r[c], (int, float)) else str(r[c])) for r in rows)) for c in cols}
    fmt = lambda v: f"{v:,}" if isinstance(v, (int, float)) else str(v)
    lines = ["  " + "  ".join(c.rjust(w[c]) for c in cols)]
    lines += ["  " + "  ".join(fmt(r[c]).rjust(w[c]) for c in cols) for r in rows]
    return "\n".join(lines)


def write_csv(led: dict, out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    for name, rows in (("holdings.csv", holdings_rows(led)), ("closed_trades.csv", led.get("closed_trades", []))):
        with open(os.path.join(out_dir, name), "w", newline="") as fh:
            if rows:
                w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--file", default=str(DEFAULT_FILE)); ap.add_argument("--all", action="store_true")
    ap.add_argument("--csv", metavar="DIR")
    a = ap.parse_args(argv)
    if not Path(a.file).exists():
        print(f"No ledger yet at {a.file} (the algo creates it at its first rebalance)."); return 1
    led = load(Path(a.file)); s = summary(led)
    print(f"ETF_Momentum PAPER portfolio | last rebalance {s['last_rebalance']}")
    print(f"  value {s['total_value']:,} (start {s['initial_capital']:,.0f}, {s['return_pct']:+.2f}%) | cash {s['cash']:,} | "
          f"realised {s['realised']:,} | unrealised {s['unrealised']:,} | {s['positions']}/{s['slots']} slots | "
          f"{s['closed_trades']} closed trades, win {s['win_pct']}%")
    print("\nHoldings (exit level = higher of entry x 0.85 and peak x 0.80):")
    print(_table(holdings_rows(led), ["symbol", "category", "qty", "entry_date", "entry_price", "last_price", "value",
                                      "weight_pct", "pnl", "pnl_pct", "exit_level", "exit_type", "room_to_exit_pct"]))
    orders = last_rebalance_orders(led)
    print(f"\nLast rebalance ({s['last_rebalance']}) orders:")
    print("\n".join("  " + o for o in orders) if orders else "  (none)")
    ct = led.get("closed_trades", [])
    show = ct if a.all else ct[-10:]
    print(f"\n{'All' if a.all else 'Last 10'} closed trades:")
    print(_table([dict(entry=t["entry_date"], exit=t["exit_date"], symbol=t["symbol"], qty=t["qty"],
                       entry_price=round(t["entry_price"], 2), exit_price=round(t["exit_price"], 2), days=t["hold_days"],
                       reason=t["exit_reason"], pnl=round(t["pnl_inr"]), pnl_pct=round(t["pnl_pct"], 1)) for t in show],
                 ["entry", "exit", "symbol", "qty", "entry_price", "exit_price", "days", "reason", "pnl", "pnl_pct"]))
    if a.csv:
        write_csv(led, a.csv); print(f"\nCSV written to {a.csv}/holdings.csv and closed_trades.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
