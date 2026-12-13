#!/usr/bin/env python3
"""MCX_Gold_Trend P&L from runtime/journal.csv.
  python pnl.py            today
  python pnl.py --month    this month
  python pnl.py --all      since the start
"""
import argparse
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import journal  # noqa: E402

ap = argparse.ArgumentParser(); ap.add_argument("--month", action="store_true"); ap.add_argument("--all", action="store_true")
a = ap.parse_args(); t = date.today()
if a.all: print(journal.format_summary(journal.summary(), "Realised P&L (all)"))
elif a.month: print(journal.format_summary(journal.summary(t.replace(day=1).isoformat(), t.isoformat()), f"Realised P&L {t:%B %Y}"))
else: print(journal.format_summary(journal.summary(t.isoformat(), t.isoformat()), f"Realised P&L {t}"))
