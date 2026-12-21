"""Stock_Momentum: rebalance rules (must match the S5d backtest), charges, ledger, scheduling. No network."""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from trading.algos.Stock_Momentum import strategy as S
from trading.algos.Stock_Momentum.config import (
    GOLD_SYMBOL, GOLD_WEIGHT, KEEP_RANK, MARKET_INDEX, MIN_HISTORY, N_HOLD, StockMomentumConfig,
)
from trading.algos.Stock_Momentum.portfolio import Portfolio, order_charges


def _frame(n_stocks=40, days=320, index_trend=0.0005, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=days)
    cols, vols = {}, {}
    for i in range(n_stocks):
        drift = 0.002 - i * 0.00008                    # S00 strongest ... S39 weakest
        cols[f"S{i:02d}"] = 100 * np.exp(np.cumsum(rng.normal(drift, 0.01, days)))
        vols[f"S{i:02d}"] = np.full(days, 2_000_000.0)  # ~Rs20 cr+ traded a day
    cols[MARKET_INDEX] = 20000 * np.exp(np.cumsum(np.full(days, index_trend)))
    cols[GOLD_SYMBOL] = 60 * np.exp(np.cumsum(np.full(days, 0.0003)))
    C, V = pd.DataFrame(cols, index=idx), pd.DataFrame(vols, index=idx)
    return C, V, [f"S{i:02d}" for i in range(n_stocks)]


def test_charges_match_backtest_scale():
    b, s = order_charges(50_000, "BUY"), order_charges(50_000, "SELL")
    assert 100 < b < 120 and 115 < s < 125          # ~0.21% buy, ~0.2% + Rs15.93 sell


def test_first_rebalance_buys_top25_and_30pct_gold():
    C, V, syms = _frame()
    p = Portfolio.new(1_000_000)
    r = S.rebalance(p, C, V, syms, {}, C.index[-1].date())
    stocks = [s for s in p.holdings if s != GOLD_SYMBOL]
    assert r.market_ok and len(stocks) == N_HOLD
    assert set(stocks) == set(r.ranked_top)
    assert abs(r.gold_weight_after - GOLD_WEIGHT) < 0.01
    assert p.cash >= 0 and p.charges_paid > 0
    slot = 0.70 * 1_000_000 / N_HOLD
    for s in stocks:
        assert p.holdings[s].value <= slot + 1e-6


def test_market_filter_sells_all_stocks_keeps_gold():
    C, V, syms = _frame()
    p = Portfolio.new(1_000_000)
    S.rebalance(p, C, V, syms, {}, C.index[-1].date())
    # index collapses below its 200-DMA next month
    nxt = pd.bdate_range(C.index[-1] + pd.Timedelta(days=1), periods=25)
    ext = pd.DataFrame({c: C[c].iloc[-1] for c in C.columns}, index=nxt)
    ext[MARKET_INDEX] = C[MARKET_INDEX].iloc[-1] * 0.5
    C2, V2 = pd.concat([C, ext]), pd.concat([V, pd.DataFrame({c: V[c].iloc[-1] for c in V.columns}, index=nxt)])
    r = S.rebalance(p, C2, V2, syms, {}, C2.index[-1].date())
    assert not r.market_ok
    assert list(p.holdings) == [GOLD_SYMBOL]
    assert all(o.reason in ("MarketFilter", "GoldTrim", "GoldTopUp") for o in r.orders)


def test_buffer_keeps_rank_within_37_and_sells_beyond():
    C, V, syms = _frame()
    p = Portfolio.new(1_000_000)
    S.rebalance(p, C, V, syms, {}, C.index[-1].date())
    held = [s for s in p.holdings if s != GOLD_SYMBOL]
    ranks = S.rank_universe(C, V, syms)
    assert all(ranks[s][0] <= KEEP_RANK for s in held)
    # a second rebalance on the same data must not churn anything except gold re-balancing
    r2 = S.rebalance(p, C, V, syms, {}, C.index[-1].date())
    assert not [o for o in r2.orders if o.symbol != GOLD_SYMBOL]


def test_illiquid_and_short_history_excluded():
    C, V, syms = _frame()
    V["S00"] = 100.0                                   # tiny volume
    C.loc[C.index[: len(C) - MIN_HISTORY + 5], "S01"] = np.nan   # too little history
    ranks = S.rank_universe(C, V, syms)
    assert "S00" not in ranks and "S01" not in ranks


def test_clean_jumps_neutralises_split():
    s = pd.Series([100.0] * 10 + [50.0] * 10, index=pd.bdate_range("2025-01-01", periods=20))
    c = S.clean_jumps(s)
    assert c.pct_change().abs().max() < 1e-9


def test_ledger_roundtrip(tmp_path):
    C, V, syms = _frame()
    p = Portfolio.new(1_000_000)
    S.rebalance(p, C, V, syms, {}, C.index[-1].date())
    f = tmp_path / "Stock_Momentum.portfolio.json"
    p.save(f)
    q = Portfolio.load_or_new(f, 1)
    assert q.to_dict() == p.to_dict()


def test_first_trading_day_detection():
    idx = pd.DatetimeIndex(["2026-12-31", "2027-01-04", "2027-01-05"])
    assert S.is_first_trading_day_of_month(idx, date(2027, 1, 4))
    assert not S.is_first_trading_day_of_month(idx, date(2027, 1, 5))


def test_config_defaults_paper():
    c = StockMomentumConfig()
    assert c.mode == "paper" and c.initial_capital == 1_000_000
