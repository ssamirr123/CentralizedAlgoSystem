"""
Daily closes and volumes from yfinance (<SYMBOL>.NS; ^INDEX symbols as-is), batch
downloaded. auto_adjust=True (split/dividend adjusted), as ETF_Momentum. Imported
lazily so the strategy logic and its tests never need yfinance or the network.
"""
from __future__ import annotations

import logging
import time
from datetime import date, timedelta

import pandas as pd

_logger = logging.getLogger("trading.Stock_Momentum.market_data")
BATCH = 50


def _yahoo(sym: str) -> str:
    return sym if sym.startswith("^") else f"{sym}.NS"


def _clean(s: pd.Series) -> pd.Series | None:
    s = pd.to_numeric(s, errors="coerce").dropna()
    s = s[s > 0] if s.name != "Volume" else s
    if s.empty:
        return None
    idx = pd.to_datetime(s.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    s.index = idx.normalize()
    return s[~s.index.duplicated(keep="last")].sort_index()


def fetch_daily(symbols: list[str], start: date, end: date) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """(closes, volumes, missing). Union calendar, closes forward-filled only (never back-filled)."""
    import yfinance as yf

    closes, vols, missing = {}, {}, []
    for i in range(0, len(symbols), BATCH):
        batch = symbols[i:i + BATCH]
        df = None
        for attempt in range(3):
            try:
                df = yf.download([_yahoo(s) for s in batch], start=start.isoformat(),
                                 end=(end + timedelta(days=1)).isoformat(), auto_adjust=True,
                                 group_by="ticker", progress=False, threads=True)
                break
            except Exception as exc:  # noqa: BLE001
                _logger.warning("yfinance batch failed (%s/3): %s", attempt + 1, exc)
                time.sleep(3)
        for sym in batch:
            try:
                sub = df[_yahoo(sym)] if (df is not None and isinstance(df.columns, pd.MultiIndex)) else df
                c = _clean(sub["Close"].rename("Close"))
                v = _clean(sub["Volume"].rename("Volume")) if "Volume" in sub else None
            except Exception:  # noqa: BLE001
                c, v = None, None
            if c is None:
                missing.append(sym)
                continue
            closes[sym] = c
            if v is not None:
                vols[sym] = v
        time.sleep(1)
    if not closes:
        return pd.DataFrame(), pd.DataFrame(), missing
    C = pd.DataFrame(closes).sort_index()
    C = C[C.index <= pd.Timestamp(end)].ffill()
    V = pd.DataFrame(vols).reindex(C.index) if vols else pd.DataFrame(index=C.index)
    return C, V, missing
