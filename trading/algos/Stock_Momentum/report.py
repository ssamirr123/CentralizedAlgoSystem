#!/usr/bin/env python3
"""Readable report of the Stock_Momentum PAPER portfolio (reads trading/data/Stock_Momentum.portfolio.json; no network).

    python3 -m trading.algos.Stock_Momentum.report              # summary, holdings, last rebalance trades
    python3 -m trading.algos.Stock_Momentum.report --all        # every closed trade
    python3 -m trading.algos.Stock_Momentum.report --csv DIR    # DIR/holdings.csv + DIR/closed_trades.csv
    python3 -m trading.algos.Stock_Momentum.report --file PATH  # another ledger file
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

try:
    from trading.algos.Stock_Momentum.config import DATA_DIR, GOLD_SYMBOL
except Exception:                                           # run directly from the algo folder
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from trading.algos.Stock_Momentum.config import DATA_DIR, GOLD_SYMBOL

DEFAULT_FILE = DATA_DIR / "Stock_Momentum.portfolio.json"


def holdings_rows(led: dict) -> list[dict]:
    hs = list(led.get("holdings", {}).values())
    total = led["cash"] + sum(h["qty"] * h["last_price"] for h in hs)
    rows = []
    for h in sorted(hs, key=lambda x: -x["qty"] * x["last_price"]):
        val, cost = h["qty"] * h["last_price"], h["qty"] * h["entry_price"]
        rows.append({"symbol": h["symbol"], "sector": h["sector"], "qty": h["qty"], "entry_date": h["entry_date"],
                     "entry_price": round(h["entry_price"], 2), "last_price": round(h["last_price"], 2),
                     "value": round(val, 2), "weight_pct": round(val / total * 100, 1) if total else 0.0,
                     "pnl_inr": round(val - cost, 2), "pnl_pct": round((val / cost - 1) * 100, 1) if cost else 0.0})
    return rows


def summary(led: dict) -> str:
    hs = led.get("holdings", {})
    total = led["cash"] + sum(h["qty"] * h["last_price"] for h in hs.values())
    gold = hs.get(GOLD_SYMBOL)
    gw = (gold["qty"] * gold["last_price"] / total * 100) if (gold and total) else 0.0
    realised = sum(t["pnl_inr"] for t in led.get("closed_trades", []))
    n = sum(1 for s in hs if s != GOLD_SYMBOL)
    filt = {True: "ON (invested)", False: "OFF (stocks in cash)", None: "not run yet"}[led.get("market_filter_on")]
    return "\n".join([
        f"Stock_Momentum PAPER | capital {led['initial_capital']:,.0f} | value {total:,.0f} "
        f"({(total / led['initial_capital'] - 1) * 100:+.1f}%)",
        f"stocks {n} | gold {gw:.1f}% | cash {led['cash']:,.0f} | market filter {filt}",
        f"realised P&L {realised:,.0f} | charges paid {led.get('charges_paid', 0):,.0f} | last rebalance {led.get('last_rebalance')}",
    ])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(DEFAULT_FILE))
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--csv")
    a = ap.parse_args(argv)
    path = Path(a.file)
    if not path.exists():
        print(f"No ledger at {path} (algo has not rebalanced yet).")
        return 1
    led = json.loads(path.read_text())
    print(summary(led))
    rows = holdings_rows(led)
    print(f"\n{'symbol':12s} {'qty':>6s} {'entry':>10s} {'last':>10s} {'wt%':>5s} {'P&L':>10s} {'%':>6s}  since")
    for r in rows:
        print(f"{r['symbol']:12s} {r['qty']:6d} {r['entry_price']:10.2f} {r['last_price']:10.2f} {r['weight_pct']:5.1f} "
              f"{r['pnl_inr']:10,.0f} {r['pnl_pct']:6.1f}  {r['entry_date']}")
    trades = led.get("closed_trades", [])
    if not a.all and led.get("last_rebalance"):
        trades = [t for t in trades if t["exit_date"] == led["last_rebalance"]]
    if trades:
        print("\nclosed trades" + ("" if a.all else " (last rebalance)"))
        for t in trades:
            print(f"  {t['exit_date']} {t['symbol']:12s} x{t['qty']:<5d} {t['exit_reason']:12s} {t['pnl_inr']:10,.0f} ({t['pnl_pct']:+.1f}%)")
    if a.csv:
        os.makedirs(a.csv, exist_ok=True)
        for name, data in (("holdings.csv", rows), ("closed_trades.csv", led.get("closed_trades", []))):
            if data:
                with open(os.path.join(a.csv, name), "w", newline="") as fh:
                    w = csv.DictWriter(fh, fieldnames=list(data[0].keys()))
                    w.writeheader(); w.writerows(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
