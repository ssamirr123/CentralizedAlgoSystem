"""Pure price/volume indicators for the screener (no network)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import pandas as pd

RSI_PERIOD = 14
VOLUME_LOOKBACK = 20
MIN_BARS = RSI_PERIOD + VOLUME_LOOKBACK + 1


@dataclass(frozen=True)
class Technicals:
    price: float
    last_date: str            # YYYY-MM-DD of the bar used
    volume: float
    avg_volume_20: float
    volume_ratio: float
    rsi: float
    change_pct: float | None  # last close vs previous close


def rsi_wilder(close: Sequence[float] | pd.Series, period: int = RSI_PERIOD) -> float | None:
    """Wilder's RSI on the last bar (same smoothing as TradingView's RSI)."""
    s = pd.Series(close, dtype="float64").dropna().tolist()
    if len(s) < period + 1:
        return None
    diffs = [b - a for a, b in zip(s[:-1], s[1:])]
    gains = [max(d, 0.0) for d in diffs]
    losses = [max(-d, 0.0) for d in diffs]
    avg_g = sum(gains[:period]) / period      # Wilder seed: simple average
    avg_l = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        avg_g = (avg_g * (period - 1) + g) / period
        avg_l = (avg_l * (period - 1) + l) / period
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    return float(100 - 100 / (1 + avg_g / avg_l))


def volume_ratio(volume: Sequence[float] | pd.Series, lookback: int = VOLUME_LOOKBACK) -> tuple[float, float, float] | None:
    """(last volume, average of the previous `lookback` bars, ratio).
    The last bar is excluded from its own average."""
    v = pd.Series(volume, dtype="float64").dropna()
    if len(v) < lookback + 1:
        return None
    last = float(v.iloc[-1])
    avg = float(v.iloc[-(lookback + 1):-1].mean())
    if avg <= 0:
        return None
    return last, avg, last / avg


def compute(df: pd.DataFrame) -> Technicals | None:
    """df: daily bars with Close and Volume columns, index = dates (ascending)."""
    if df is None or df.empty or "Close" not in df or "Volume" not in df:
        return None
    df = df[["Close", "Volume"]].dropna()
    df = df[df["Close"] > 0]
    if len(df) < MIN_BARS:
        return None
    vr = volume_ratio(df["Volume"])
    rsi = rsi_wilder(df["Close"])
    if vr is None or rsi is None:
        return None
    close = df["Close"]
    chg = float((close.iloc[-1] / close.iloc[-2] - 1) * 100) if len(close) > 1 else None
    last_idx = pd.Timestamp(df.index[-1])
    return Technicals(
        price=float(close.iloc[-1]),
        last_date=last_idx.strftime("%Y-%m-%d"),
        volume=vr[0],
        avg_volume_20=vr[1],
        volume_ratio=vr[2],
        rsi=rsi,
        change_pct=chg,
    )
