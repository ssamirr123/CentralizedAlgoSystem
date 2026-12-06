"""
Monthly momentum rotation -- the same rebalancing sequence as the backtest
(ETF_Momentum_Test_1.py), applied to a persistent Portfolio.

rebalance()     v1: original rules, equal 1/N at entry, never re-sized.
rebalance_v2()  v2: same signal and exits + risk layer (research E14):
                re-weight to targets, per-ETF and group caps, 16% vol target.

Pure logic, no I/O: takes a DataFrame of daily closes (index = dates,
columns = NSE symbols, forward-filled, never back-filled) and mutates the
portfolio, returning the orders it filled. Paper fills happen at the
rebalance day's close, exactly as the backtest assumes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import pandas as pd

from trading.algos.ETF_Momentum.config import (
    CATEGORY, DMA_PERIOD, GROUP_CAPS, LB, LIQUID_PARK_SYMBOL, LIQUID_RATE, MAX_WEIGHT, MIN_HISTORY, N_HOLD,
    REWEIGHT_BAND, SL_PCT, TRAIL_PCT, VOL_FALLBACK, VOL_LOOKBACK, VOL_MIN_OBS, VOL_TARGET, WEIGHTS,
)
from trading.algos.ETF_Momentum.portfolio import Portfolio


@dataclass(frozen=True)
class Order:
    side: str             # "BUY" / "SELL"
    symbol: str
    qty: int
    price: float
    reason: str           # "ENTRY" / "SL" / "Trail" / "Rotation"; v2 also "TopUp" / "Trim" / "Cap"
    score: float | None = None
    pnl_inr: float | None = None


@dataclass(frozen=True)
class RebalanceResult:
    as_of: date
    orders: list[Order]
    top: list[str]
    skipped_below_dma: list[str]
    interest: float
    value_after: float
    # v2 only
    targets: dict[str, float] | None = None       # symbol -> target weight (fraction of value)
    est_vol: float | None = None                  # estimated portfolio volatility before scaling
    exposure: float | None = None                 # sum of target weights after caps and vol scaling
    liquid_park: float | None = None              # cash meant to sit in LIQUIDBEES after the orders


def momentum_scores(closes: pd.DataFrame) -> dict[str, float]:
    """Score = 0.15*ret_1m + 0.40*ret_3m + 0.30*ret_6m + 0.15*ret_12m (in %),
    for every ETF with at least MIN_HISTORY rows. "N trading days ago" is
    positional: iloc[-(N+1)] with today at iloc[-1]."""
    scores = {}
    for sym in closes.columns:
        s = closes[sym].dropna()
        if len(s) < MIN_HISTORY:
            continue
        p0 = s.iloc[-1]
        rets = [(p0 - s.iloc[-(lb + 1)]) / s.iloc[-(lb + 1)] * 100 for lb in LB]
        scores[sym] = sum(w * r for w, r in zip(WEIGHTS, rets))
    return scores


def above_dma(series: pd.Series) -> bool:
    s = series.dropna()
    return len(s) > 0 and s.iloc[-1] > s.iloc[-DMA_PERIOD:].mean()


def is_first_trading_day_of_month(index: pd.DatetimeIndex, day: date) -> bool:
    ts = pd.Timestamp(day)
    if ts not in index:
        return False
    same_month = index[(index.year == ts.year) & (index.month == ts.month)]
    return same_month[0] == ts


def rebalance(portfolio: Portfolio, closes: pd.DataFrame, as_of: date) -> RebalanceResult:
    """Run one rebalance at as_of's close. closes must contain as_of."""
    closes = closes.loc[: pd.Timestamp(as_of)]
    if closes.empty or closes.index[-1] != pd.Timestamp(as_of):
        raise ValueError(f"no close for {as_of} in price data")
    last = closes.iloc[-1]

    # Step 1 -- accrue liquid interest on idle cash
    interest = portfolio.accrue_interest(as_of, LIQUID_RATE)

    # Steps 2 & 3 -- mark to market, ratchet peaks
    for sym, h in portfolio.holdings.items():
        px = last.get(sym)
        if px is not None and not pd.isna(px):
            h.last_price = float(px)
        h.peak = max(h.peak, h.last_price)

    # Steps 4 & 5 -- score, rank, target top N
    scores = momentum_scores(closes)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top = [sym for sym, _ in ranked[:N_HOLD]]

    orders: list[Order] = []

    # Step 6 -- exits in priority order: hard SL -> trailing -> rotation
    for sym in list(portfolio.holdings):
        h = portfolio.holdings[sym]
        cp = h.last_price
        if cp <= h.entry_price * (1 - SL_PCT):
            reason = "SL"
        elif cp <= h.peak * (1 - TRAIL_PCT):
            reason = "Trail"
        elif sym not in top:
            reason = "Rotation"
        else:
            continue
        trade = portfolio.sell(sym, cp, as_of, reason)
        orders.append(Order("SELL", sym, trade["qty"], cp, reason, pnl_inr=trade["pnl_inr"]))

    # Step 7 -- entries: top-N not held, gated by 200-DMA; a failed gate
    # leaves the slot empty (no substitution with #N+1)
    allocation = portfolio.total_value() / N_HOLD
    skipped = []
    for sym in top:
        if sym in portfolio.holdings:
            continue
        if not above_dma(closes[sym]):
            skipped.append(sym)
            continue
        cp = float(last[sym])
        # Whole units; capped by available cash (drifted winners can leave < 1/N in cash)
        qty = min(math.floor(allocation / cp), math.floor(portfolio.cash / cp))
        if qty <= 0:
            continue
        portfolio.buy(sym, CATEGORY.get(sym, "Unknown"), qty, cp, as_of, scores[sym])
        orders.append(Order("BUY", sym, qty, cp, "ENTRY", score=scores[sym]))

    portfolio.last_rebalance = as_of.isoformat()
    return RebalanceResult(as_of, orders, top, skipped, interest, portfolio.total_value())


# ─── v2: risk layer ──────────────────────────────────────────────────────────
def annual_vol(series: pd.Series) -> float:
    """Annualised stdev of the last VOL_LOOKBACK daily returns (forward-filled
    closes, as the backtest); VOL_FALLBACK if it can't be estimated."""
    r = series.pct_change(fill_method=None).iloc[-VOL_LOOKBACK:].dropna()
    if len(r) < VOL_MIN_OBS:
        return VOL_FALLBACK
    v = float(r.std() * math.sqrt(252))
    return v if math.isfinite(v) and v > 0.02 else VOL_FALLBACK


def target_weights(symbols: list[str], vols: dict[str, float]) -> tuple[dict[str, float], float, float]:
    """Equal 1/N slots -> per-ETF cap -> group caps (excess stays cash) -> scale
    everything so sum(weight x vol) <= VOL_TARGET. Returns (weights, est_vol, exposure)."""
    if not symbols:
        return {}, 0.0, 0.0
    w = {s: min(1.0 / N_HOLD, MAX_WEIGHT) for s in symbols}
    for group, cap in GROUP_CAPS.items():
        members = [s for s in symbols if CATEGORY.get(s) == group]
        total = sum(w[s] for s in members)
        if total > cap:
            for s in members:
                w[s] *= cap / total
    est = sum(w[s] * vols[s] for s in symbols)
    if est > VOL_TARGET:
        k = VOL_TARGET / est
        w = {s: x * k for s, x in w.items()}
    return w, est, sum(w.values())


def rebalance_v2(portfolio: Portfolio, closes: pd.DataFrame, as_of: date) -> RebalanceResult:
    """v1 signal and exits, then re-weight every holding to its target. Fills at as_of's close."""
    closes = closes.loc[: pd.Timestamp(as_of)]
    if closes.empty or closes.index[-1] != pd.Timestamp(as_of):
        raise ValueError(f"no close for {as_of} in price data")
    last = closes.iloc[-1]
    interest = portfolio.accrue_interest(as_of, LIQUID_RATE)
    for sym, h in portfolio.holdings.items():
        px = last.get(sym)
        if px is not None and not pd.isna(px):
            h.last_price = float(px)
        h.peak = max(h.peak, h.last_price)

    scores = momentum_scores(closes)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top = [sym for sym, _ in ranked[:N_HOLD]]
    orders: list[Order] = []

    # exits exactly as v1: hard SL -> trailing -> rotation
    for sym in list(portfolio.holdings):
        h = portfolio.holdings[sym]
        cp = h.last_price
        if cp <= h.entry_price * (1 - SL_PCT):
            reason = "SL"
        elif cp <= h.peak * (1 - TRAIL_PCT):
            reason = "Trail"
        elif sym not in top:
            reason = "Rotation"
        else:
            continue
        trade = portfolio.sell(sym, cp, as_of, reason)
        orders.append(Order("SELL", sym, trade["qty"], cp, reason, pnl_inr=trade["pnl_inr"]))

    # target set: kept holdings + top-N not held that pass the 200-DMA gate
    skipped, new = [], []
    for sym in top:
        if sym in portfolio.holdings:
            continue
        if not above_dma(closes[sym]):
            skipped.append(sym)
            continue
        new.append(sym)
    target_set = list(portfolio.holdings) + new
    vols = {s: annual_vol(closes[s]) for s in target_set}
    weights, est_vol, exposure = target_weights(target_set, vols)

    nav = portfolio.total_value()
    band = REWEIGHT_BAND * nav
    target_qty = {s: math.floor(weights[s] * nav / float(last[s])) for s in target_set}

    # trims first (frees cash), then buys/top-ups, largest target first
    for sym in list(portfolio.holdings):
        h = portfolio.holdings[sym]
        excess = h.qty - target_qty.get(sym, 0)
        if excess <= 0:
            continue
        cp = h.last_price
        if target_qty.get(sym, 0) == 0:
            trade = portfolio.sell(sym, cp, as_of, "Cap")
            orders.append(Order("SELL", sym, trade["qty"], cp, "Cap", pnl_inr=trade["pnl_inr"]))
        elif excess * cp > band:
            trade = portfolio.trim(sym, excess, cp, as_of, "Trim")
            orders.append(Order("SELL", sym, excess, cp, "Trim", pnl_inr=trade["pnl_inr"]))
    for sym in sorted(target_set, key=lambda s: -weights[s]):
        cp = float(last[sym])
        held = portfolio.holdings.get(sym)
        cur = held.qty if held else 0
        need = target_qty[sym] - cur
        if need <= 0 or (held and need * cp <= band):
            continue
        qty = min(need, math.floor(portfolio.cash / cp))
        if qty <= 0:
            continue
        if held:
            portfolio.add(sym, qty, cp)
            orders.append(Order("BUY", sym, qty, cp, "TopUp", score=scores.get(sym)))
        else:
            portfolio.buy(sym, CATEGORY.get(sym, "Unknown"), qty, cp, as_of, scores[sym])
            orders.append(Order("BUY", sym, qty, cp, "ENTRY", score=scores[sym]))

    portfolio.last_rebalance = as_of.isoformat()
    return RebalanceResult(as_of, orders, top, skipped, interest, portfolio.total_value(),
                           targets={s: round(x, 4) for s, x in weights.items()}, est_vol=round(est_vol, 4),
                           exposure=round(exposure, 4), liquid_park=round(portfolio.cash, 2))


def pledge_actions(orders: list[Order]) -> dict[str, list[str]]:
    """What to do with the pledged collateral after a rebalance (manual, via the broker app):
    un-pledge before selling, pledge new units after settlement (T+1)."""
    unpledge = [f"{o.symbol} x{o.qty}" for o in orders if o.side == "SELL"]
    pledge = [f"{o.symbol} x{o.qty}" for o in orders if o.side == "BUY"]
    return {"unpledge_before_sell": unpledge, "pledge_after_settlement": pledge,
            "liquid_park_symbol": [LIQUID_PARK_SYMBOL]}
