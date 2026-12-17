"""Signal-vs-fill log, one CSV per algo: <algo>/runtime/fills.csv (git-ignored).

One row per order that changed a position:
  ts, algo, mode (PAPER/LIVE), strategy, kind (ENTRY/EXIT), reason, symbol, side, qty,
  ref_px      price the strategy decided on (signal candle close / trigger level), if known
  signal_px   market price (LTP) the moment the order was sent
  fill_px     average fill price
  slip_pts    fill vs signal_px, positive = worse for us (paid more on a BUY, got less on a SELL)
  slip_rs     slip_pts x qty
  latency_ms  order sent -> filled (blank for paper / resting SL fills)

Best effort: a logging failure never breaks trading. Read it back with read(path) or
tools/weekly_check.py.
"""
from __future__ import annotations

import csv
import os
import threading
from datetime import datetime

COLS = ["ts", "algo", "mode", "strategy", "kind", "reason", "symbol", "side", "qty",
        "ref_px", "signal_px", "fill_px", "slip_pts", "slip_rs", "latency_ms"]
_lock = threading.Lock()


def slippage(side: str, signal_px, fill_px) -> float | None:
    """Points lost to execution vs the price when the order went in (positive = adverse)."""
    if signal_px in (None, "") or fill_px in (None, ""):
        return None
    s, f = float(signal_px), float(fill_px)
    return round(f - s if str(side).upper().startswith("B") else s - f, 2)


def record(runtime_dir, algo: str, mode: str, strategy: str, kind: str, reason: str, symbol: str, side: str,
           qty, signal_px=None, fill_px=None, ref_px=None, latency_ms=None, ts: str | None = None) -> dict | None:
    try:
        slip = slippage(side, signal_px, fill_px)
        row = {"ts": ts or f"{datetime.now():%Y-%m-%d %H:%M:%S}", "algo": algo, "mode": mode, "strategy": strategy,
               "kind": kind, "reason": reason, "symbol": symbol, "side": str(side).upper(), "qty": int(qty or 0),
               "ref_px": "" if ref_px is None else round(float(ref_px), 2),
               "signal_px": "" if signal_px is None else round(float(signal_px), 2),
               "fill_px": "" if fill_px is None else round(float(fill_px), 2),
               "slip_pts": "" if slip is None else slip,
               "slip_rs": "" if slip is None else round(slip * int(qty or 0), 2),
               "latency_ms": "" if latency_ms is None else int(latency_ms)}
        path = os.path.join(str(runtime_dir), "fills.csv")
        with _lock:
            os.makedirs(str(runtime_dir), exist_ok=True)
            new = not os.path.exists(path)
            with open(path, "a", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=COLS)
                if new:
                    w.writeheader()
                w.writerow(row)
        return row
    except Exception as e:                                  # never let logging break an order path
        print(f"[FILL LOG] write failed: {e}")
        return None


def read(path, frm: str | None = None, to: str | None = None) -> list[dict]:
    """Rows with ts date in [frm, to] (ISO dates, inclusive)."""
    if not os.path.exists(str(path)):
        return []
    with open(str(path)) as fh:
        return [r for r in csv.DictReader(fh) if not ((frm and r["ts"][:10] < frm) or (to and r["ts"][:10] > to))]
