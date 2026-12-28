"""Angel One getMarketData("FULL") -> {token: {ltp, bid, ask, trade_ts, volume}} (last price, best bid/ask, last trade time)."""
from __future__ import annotations

import time
from datetime import datetime

import config

try:
    from trading.common.angel_rate_limit import wait as _wait
except Exception:            # pacing is best effort
    def _wait(kind):
        return 0.0

_FMTS = ("%d-%b-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")


def _ts(s):
    if not s:
        return None
    s = str(s).strip().split(".")[0]
    for cand in (s, s[:19]):
        for f in _FMTS:
            try:
                return datetime.strptime(cand, f)
            except ValueError:
                continue
    return None


def _best(depth, side):
    for lvl in (depth or {}).get(side) or []:
        try:
            p = float(lvl.get("price") or 0)
            if p > 0 and float(lvl.get("quantity") or 0) > 0:
                return p
        except (TypeError, ValueError):
            continue
    return None


def parse(row: dict) -> dict:
    ltp = row.get("ltp")
    try:
        ltp = float(ltp) if ltp is not None else None
    except (TypeError, ValueError):
        ltp = None
    return dict(ltp=ltp if ltp and ltp > 0 else None, bid=_best(row.get("depth"), "buy"), ask=_best(row.get("depth"), "sell"),
                trade_ts=_ts(row.get("exchTradeTime") or row.get("lastTradeTime")), volume=float(row.get("tradeVolume") or 0))


def full(tokens, retries: int = 3) -> dict:
    """FULL quotes for MCX tokens (batched, paced, retried). Missing tokens are simply absent from the result."""
    out, toks = {}, [str(t) for t in tokens]
    for i in range(0, len(toks), config.QUOTE_BATCH):
        chunk = toks[i:i + config.QUOTE_BATCH]
        for attempt in range(1, retries + 1):
            try:
                _wait("quote")
                r = config.objconn.getMarketData("FULL", {config.EXCH: chunk})
                for row in ((r or {}).get("data") or {}).get("fetched") or []:
                    out[str(row.get("symbolToken"))] = parse(row)
                break
            except Exception as e:
                print(f"[API RETRY] getMarketData {attempt}/{retries}: {e}")
                time.sleep(1.5 * attempt)
    return out
