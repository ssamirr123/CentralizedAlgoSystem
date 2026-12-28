"""
Paper run vs the backtests:  python3 trading/algos/MCX_Gold_Straddle/tools/paper_vs_backtest.py
Per instrument and evening: net at last price (no slippage, like the backtest's prices) and at quotes (sell at bid, buy
at ask), and the real spread cost as % of the premium. Go-live gate (README): ~40-50 evenings per instrument, results
inside the backtest range and spread cost <= ~0.5-1% of the premium per side.
"""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import journal  # noqa: E402

# 1 lot, per evening: win %, average net at 0.5% / 1% slippage, worst evening
BT = {"gold_straddle": dict(src="M14 A, Apr 2022 - Nov 2026", win=69, avg_05=485, avg_10=231, worst=-31575),
      "crude_straddle": dict(src="M17 CRUDEOIL, Jan 2021 - Nov 2026", win=68, avg_05=822, avg_10=376, worst=-23218)}


def report(strategy: str, evs: dict):
    bt = BT.get(strategy, {})
    n = len(evs); nets = [e["net"] for e in evs.values()]
    q = [e for e in evs.values() if e["quoted"]]
    print(f"\n{strategy}: {n} paper evenings  (backtest {bt.get('src', '-')} in brackets, 1 lot)")
    print(f"  win rate          {100 * sum(x > 0 for x in nets) / n:5.0f}%   [{bt.get('win', '-')}%]")
    print(f"  avg per evening   Rs {sum(nets) / n:8,.0f} at last price   [Rs {bt.get('avg_05', '-')} at 0.5% slippage, Rs {bt.get('avg_10', '-')} at 1%]")
    if q:
        print(f"  avg per evening   Rs {sum(e['netq'] for e in q) / len(q):8,.0f} at quotes ({len(q)} evenings with bid/ask)")
        sc = 100 * sum(e["spread"] for e in q) / max(1.0, sum(e["prem"] for e in q))
        print(f"  spread cost       {sc:5.2f}% of premium traded (both sides averaged)   [go-live: <= ~0.5-1% per side]")
    print(f"  worst evening     Rs {min(nets):8,.0f}   [Rs {bt.get('worst', 0):,}]")
    print(f"  total             Rs {sum(nets):8,.0f} at last price" + (f", Rs {sum(e['netq'] for e in q):,.0f} at quotes" if q else ""))
    if n < 40:
        print(f"  -> {n} evenings so far: too few to judge (aim for 40-50).")


def main():
    by = defaultdict(lambda: defaultdict(lambda: dict(net=0.0, netq=0.0, quoted=True, prem=0.0, spread=0.0)))
    for r in journal.rows():
        e = by[r.get("strategy") or "gold_straddle"][r["entry_dt"][:10]]
        e["net"] += float(r["net_rs"] or 0)
        if r.get("net_quotes_rs"):
            e["netq"] += float(r["net_quotes_rs"]); e["spread"] += float(r["spread_cost_rs"] or 0)
        else:
            e["quoted"] = False
        e["prem"] += (float(r["entry"]) + float(r["exit"])) * float(r["qty"])
    if not by:
        print("no paper trades yet"); return
    for strategy in sorted(by):
        report(strategy, by[strategy])


if __name__ == "__main__":
    main()
