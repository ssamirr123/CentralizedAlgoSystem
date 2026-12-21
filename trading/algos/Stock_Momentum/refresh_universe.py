#!/usr/bin/env python3
"""Refresh universe.csv from NSE's current NIFTY 500 list (needs internet; run on the server or your Mac).

    python3 -m trading.algos.Stock_Momentum.refresh_universe

NSE reconstitutes the index twice a year (March / September); run this after each change.
"""
from __future__ import annotations

import csv
import io
import sys
from pathlib import Path

URLS = (
    "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv",
    "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
)
OUT = Path(__file__).resolve().parent / "universe.csv"


def main() -> int:
    import requests

    text = None
    for url in URLS:
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
            r.raise_for_status()
            text = r.text
            break
        except Exception as exc:  # noqa: BLE001
            print(f"failed {url}: {exc}")
    if text is None:
        return 1
    rows = list(csv.DictReader(io.StringIO(text)))
    with open(OUT, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["symbol", "name", "sector"])
        for r in rows:
            w.writerow([r["Symbol"].strip(), r["Company Name"].strip(), r["Industry"].strip()])
    print(f"wrote {len(rows)} symbols to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
