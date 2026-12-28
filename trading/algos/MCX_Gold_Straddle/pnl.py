"""python pnl.py [--month | --all]  -> P&L at last price and at quotes from runtime/journal.csv."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import journal  # noqa: E402

t = date.today()
frm = None if "--all" in sys.argv else (t.replace(day=1).isoformat() if "--month" in sys.argv else t.isoformat())
print(journal.format_summary(journal.summary(frm, t.isoformat()), f"MCX_Gold_Straddle P&L {'all' if frm is None else frm + ' to ' + t.isoformat()}"))
