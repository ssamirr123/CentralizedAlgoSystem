#!/usr/bin/env python3
"""NiftyPositionTrade P&L from runtime/journal.csv (closed condors) and the open position from runtime/state.json.
  python pnl.py            this month
  python pnl.py --all      since the start
"""
import argparse
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
import journal  # noqa: E402

ap = argparse.ArgumentParser(); ap.add_argument("--all", action="store_true")
a = ap.parse_args(); t = date.today()
if a.all: print(journal.format_summary(journal.summary(), "Realised P&L (all)"))
else: print(journal.format_summary(journal.summary(t.replace(day=1).isoformat(), t.isoformat()), f"Realised P&L {t:%B %Y}"))
try:
    st = json.load(open(config.STATE_FILE)); p = st.get("core", {}).get("pos")
    print("Open condor:", json.dumps(p) if p else "none")
except Exception:
    print("Open condor: none (no state file)")
