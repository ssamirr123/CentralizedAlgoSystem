"""
Monthly stock momentum rotation -- the rebalance sequence of the research
backtest (STOCKS_RESEARCH code/s5b_risk_variants.py, variant C at 25 stocks /
buffer 37, blended 70/30 with GOLDBEES), applied to a persistent Portfolio.

Pure logic, no I/O: takes daily closes and volumes (index = dates, columns =
NSE symbols plus the market index and GOLDBEES, closes forward-filled, never
back-filled) and mutates the portfolio, returning the orders it filled. Paper
fills happen at the rebalance day's close.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import pandas as pd

from trading.algos.Stock_Momentum.config import (
    CASH_RATE, DMA_PERIOD, GOLD_BAND, GOLD_SYMBOL, GOLD_WEIGHT, JUMP_DOWN, JUMP_UP, KEEP_RANK, LB,
    LIQ_LOOKBACK, LIQ_MIN_OBS, MARKET_INDEX, MIN_HISTORY, MIN_TRADED_VALUE, N_HOLD, STOCK_WEIGHT, WEIGHTS,
)
from trading.algos.Stock_Momentum.portfolio import Portfolio


@dataclass(frozen=True)
class Order:
    side: str
    symbol: str
    qty: int
    price: float
    reason: str            # ENTRY / Rotation / Ineligible / MarketFilter / GoldTopUp / GoldTrim
    score: float | None = None
    rank: int | None = None
    pnl_inr: float | None = None


@dataclass(frozen=True)
class RebalanceResult:
    as_of: date
    orders: list[Order]
    market_ok: bool
    ranked_top: list[str]          # top N_HOLD eligible by score
    eligible_count: int
    interest: float
    value_after: float
    gold_weight_after: float


def clean_jumps(closes: pd.Series) -> pd.Series:
    """Neutralise one-day moves <= -45% or >= +80% (missed splits/bonuses in Yahoo data) by
    back-adjusting earlier history, as the backtest does. Signals only; fills use raw closes."""
    s = closes.dropna()
    r = s.pct_change()
    bad = r[(r <= JUMP_DOWN) | (r >= JUMP_UP)]
    if bad.empty:
        return s
    out = s.copy()
    for d, rv in bad.items():
        out.loc[out.index < d] *= (1 + rv)
    return out


def momentum_score(s: pd.Series) -> float | None:
    """Score in % for one cleaned close series; None without MIN_HISTORY rows.
    'N sessions ago' is positional: iloc[-(N+1)] with today at iloc[-1]."""
    if len(s) < MIN_HISTORY:
        return None
    p0 = s.iloc[-1]
    return sum(w * (p0 / s.iloc[-(lb + 1)] - 1) * 100 for w, lb in zip(WEIGHTS, LB))


def above_dma(s: pd.Series) -> bool:
    return bool(len(s) >= DMA_PERIOD and s.iloc[-1] > s.iloc[-DMA_PERIOD:].mean())


def liquid_enough(close: pd.Series, volume: pd.Series | None) -> bool:
    if volume is None:
        return False
    tv = (close * volume).dropna().iloc[-LIQ_LOOKBACK:]
    return len(tv) >= LIQ_MIN_OBS and float(tv.median()) >= MIN_TRADED_VALUE


def rank_universe(closes: pd.DataFrame, volumes: pd.DataFrame, symbols: list[str]) -> dict[str, tuple[int, float]]:
    """{symbol: (rank, score)} for every eligible stock (history, 200-DMA, liquidity), rank 1 = best."""
    scored = {}
    for sym in symbols:
        if sym not in closes:
            continue
        s = clean_jumps(closes[sym])
        sc = momentum_score(s)
        if sc is None or not math.isfinite(sc) or not above_dma(s):
            continue
        vol = volumes[sym] if sym in volumes else None
        if not liquid_enough(closes[sym], vol):
            continue
        scored[sym] = float(sc)
    ordered = sorted(scored.items(), key=lambda kv: kv[1], reverse=True)
    return {sym: (i + 1, sc) for i, (sym, sc) in enumerate(ordered)}


def market_ok(closes: pd.DataFrame) -> bool:
    """NIFTY 500 index above its 200-day SMA -> stocks allowed. Missing index data -> allowed (logged by caller)."""
    if MARKET_INDEX not in closes:
        return True
    s = closes[MARKET_INDEX].dropna()
    return bool(len(s) < DMA_PERIOD or s.iloc[-1] > s.iloc[-DMA_PERIOD:].mean())


def is_first_trading_day_of_month(index: pd.DatetimeIndex, day: date) -> bool:
    ts = pd.Timestamp(day)
    if ts not in index:
        return False
    same = index[(index.year == ts.year) & (index.month == ts.month)]
    return same[0] == ts


def rebalance(portfolio: Portfolio, closes: pd.DataFrame, volumes: pd.DataFrame, symbols: list[str],
              sectors: dict[str, str], as_of: date) -> RebalanceResult:
    """One monthly rebalance at as_of's close. closes must contain as_of."""
    closes = closes.loc[: pd.Timestamp(as_of)]
    volumes = volumes.loc[: pd.Timestamp(as_of)] if not volumes.empty else volumes
    if closes.empty or closes.index[-1] != pd.Timestamp(as_of):
        raise ValueError(f"no close for {as_of} in price data")
    last = closes.iloc[-1]
    interest = portfolio.accrue_interest(as_of, CASH_RATE)
    for sym, h in portfolio.holdings.items():
        px = last.get(sym)
        if px is not None and not pd.isna(px):
            h.last_price = float(px)

    ok = market_ok(closes)
    ranks = rank_universe(closes, volumes, symbols)
    top = [s for s, (r, _) in sorted(ranks.items(), key=lambda kv: kv[1][0])[:N_HOLD]]
    orders: list[Order] = []

    # 1) stock exits: market filter -> everything; else ineligible or ranked below KEEP_RANK
    for sym in [s for s in portfolio.holdings if s != GOLD_SYMBOL]:
        h = portfolio.holdings[sym]
        if not ok:
            reason = "MarketFilter"
        elif sym not in ranks:
            reason = "Ineligible"
        elif ranks[sym][0] > KEEP_RANK:
            reason = "Rotation"
        else:
            continue
        t = portfolio.sell(sym, None, h.last_price, as_of, reason)
        orders.append(Order("SELL", sym, t["qty"], h.last_price, reason, rank=ranks.get(sym, (None,))[0],
                            pnl_inr=t["pnl_inr"]))

    # 2) gold sleeve back to GOLD_WEIGHT of value (band GOLD_BAND)
    nav = portfolio.total_value()
    gpx = last.get(GOLD_SYMBOL)
    if gpx is not None and not pd.isna(gpx) and gpx > 0:
        gpx = float(gpx)
        held = portfolio.holdings.get(GOLD_SYMBOL)
        cur = held.qty * gpx if held else 0.0
        diff = GOLD_WEIGHT * nav - cur
        if diff < -GOLD_BAND * nav and held:
            q = min(held.qty, math.floor(-diff / gpx))
            if q > 0:
                held.last_price = gpx
                t = portfolio.sell(GOLD_SYMBOL, q, gpx, as_of, "GoldTrim")
                orders.append(Order("SELL", GOLD_SYMBOL, q, gpx, "GoldTrim", pnl_inr=t["pnl_inr"]))
        elif diff > GOLD_BAND * nav:
            q = portfolio.affordable_qty(gpx, diff)
            if q > 0:
                portfolio.buy(GOLD_SYMBOL, "Gold", q, gpx, as_of, None)
                orders.append(Order("BUY", GOLD_SYMBOL, q, gpx, "GoldTopUp"))

    # 3) stock entries: refill to N_HOLD from the top, each 1/N of the stock sleeve
    if ok:
        per = STOCK_WEIGHT * nav / N_HOLD
        n_stocks = sum(1 for s in portfolio.holdings if s != GOLD_SYMBOL)
        for sym in top:
            if n_stocks >= N_HOLD:
                break
            if sym in portfolio.holdings:
                continue
            px = float(last[sym])
            q = portfolio.affordable_qty(px, per)
            if q <= 0:
                continue                        # price above the slot size or no cash: slot stays empty
            r, sc = ranks[sym]
            portfolio.buy(sym, sectors.get(sym, "Unknown"), q, px, as_of, sc)
            orders.append(Order("BUY", sym, q, px, "ENTRY", score=sc, rank=r))
            n_stocks += 1

    portfolio.last_rebalance = as_of.isoformat()
    portfolio.market_filter_on = ok
    v = portfolio.total_value()
    g = portfolio.holdings.get(GOLD_SYMBOL)
    return RebalanceResult(as_of, orders, ok, top, len(ranks), float(interest), float(v), float(g.value / v) if (g and v) else 0.0)
