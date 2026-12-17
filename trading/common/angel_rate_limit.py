"""
Shared (cross-process) pacing for Angel One market-data calls.

NEP, SEP, MCX_Gold_Trend and NiftyPositionTrade run as separate processes on one
box with ONE Angel login. Each paced its own calls, but together they burst
(e.g. 09:16: NEP and SEP both start up / place stops) and Angel answers
"Access denied because of exceeding access rate".

wait(kind) blocks until at least GAP[kind] seconds have passed since the last
call of that kind by ANY process on this machine. Coordination is a small
timestamp file under an exclusive fcntl lock (ANGEL_RATE_DIR, default
/tmp/angel_rate). Best effort by design: if locking is unavailable or fails,
it returns immediately - pacing must never stop trading.
"""
from __future__ import annotations

import os
import time

try:
    import fcntl
except ImportError:                      # Windows dev machines: no cross-process pacing
    fcntl = None

GAP = {"history": 1.0,                   # getCandleData (Angel refuses bursts well below its published 3/s)
       "quote": 0.35}                    # ltpData / getMarketData
MAX_WAIT = 10.0                          # never sleep longer than this per call


def _dir() -> str:
    return os.environ.get("ANGEL_RATE_DIR", "/tmp/angel_rate")


def wait(kind: str) -> float:
    """Pace one call of `kind`; returns the seconds slept (0 if no waiting or no locking)."""
    gap = float(GAP.get(kind, 0.35))
    if fcntl is None or gap <= 0:
        return 0.0
    try:
        os.makedirs(_dir(), exist_ok=True)
        with open(os.path.join(_dir(), f"{kind}.ts"), "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                fh.seek(0)
                txt = fh.read().strip()
                last = float(txt) if txt else 0.0
                now = time.time()
                w = min(MAX_WAIT, last + gap - now)
                if w > 0:
                    time.sleep(w)
                    now = time.time()
                else:
                    w = 0.0
                fh.seek(0); fh.truncate(); fh.write(f"{now:.6f}"); fh.flush()
                return w
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
    except Exception:
        return 0.0
