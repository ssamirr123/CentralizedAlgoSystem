"""
Re-post the control centre's daily P&L history from journal.csv (realised P&L after charges, per exit date).

Before 14 Dec 2026 NEP/SEP reported "realised today + open MTM" as the day's P&L, so an overnight leg's
open profit was booked on the day it was opened and again on the day it closed. This rewrites those days.

Dry run by default (prints what it would send). Run on the server that holds the journal:

    STRATEGY_NAME=NiftyEdgePortfolio SERVER_NAME=samir_linux API_BASE_URL=... CONTROL_API_KEY=... \\
        python3 trading/algos/NiftyEdgePortfolio/backfill_daily_pnl.py --from 2026-10-01 --send

SEP:  --journal trading/algos/SensexEdgePortfolio/runtime/journal.csv  with STRATEGY_NAME=SensexEdgePortfolio.
--zero-missing also posts 0 for weekdays in the range with no closed legs (days that only had open MTM).
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))


def daily_realised(journal_path: str, frm: str | None = None, to: str | None = None) -> dict[str, tuple[float, int]]:
    out: dict[str, list] = defaultdict(lambda: [0.0, 0])
    with open(journal_path) as fh:
        for r in csv.DictReader(fh):
            d = r["exit_dt"][:10]
            if (frm and d < frm) or (to and d > to):
                continue
            out[d][0] += float(r["net_rs"] or 0)
            out[d][1] += 1
    return {d: (round(v[0], 2), v[1]) for d, v in sorted(out.items())}


def plan(journal_path: str, frm: str, to: str, zero_missing: bool) -> list[tuple[str, float, int]]:
    days = daily_realised(journal_path, frm, to)
    if zero_missing:
        d, end = date.fromisoformat(frm), date.fromisoformat(to)
        while d <= end:
            if d.weekday() < 5:
                days.setdefault(d.isoformat(), (0.0, 0))
            d += timedelta(days=1)
    return [(d, *days[d]) for d in sorted(days)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--journal", default=str(HERE / "runtime" / "journal.csv"))
    ap.add_argument("--from", dest="frm", required=True, help="YYYY-MM-DD")
    ap.add_argument("--to", default=date.today().isoformat(), help="YYYY-MM-DD (default today)")
    ap.add_argument("--zero-missing", action="store_true")
    ap.add_argument("--send", action="store_true", help="actually POST (default: dry run)")
    a = ap.parse_args(argv)
    rows = plan(a.journal, a.frm, a.to, a.zero_missing)
    name, server, url, key = (os.environ.get(k) for k in ("STRATEGY_NAME", "SERVER_NAME", "API_BASE_URL", "CONTROL_API_KEY"))
    for d, pnl, n in rows:
        print(f"{d}  {pnl:>12,.2f}  {n:>3} closed legs")
    if not a.send:
        print(f"dry run: {len(rows)} days. Add --send to post them as {name or '<STRATEGY_NAME>'} @ {server or '<SERVER_NAME>'}.")
        return 0
    if not (name and server and url and key):
        print("STRATEGY_NAME, SERVER_NAME, API_BASE_URL and CONTROL_API_KEY must be set to --send")
        return 2
    from trading.common.reporting import report_daily_pnl
    ok = sum(bool(report_daily_pnl(url, key, name, server, pnl=pnl, trade_count=n, for_date=date.fromisoformat(d)))
             for d, pnl, n in rows)
    print(f"posted {ok}/{len(rows)} days")
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
