"""ETF_Momentum v2 risk layer: target weights, group caps, vol target, re-weighting (research E14)."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from trading.algos.ETF_Momentum.config import (
    CATEGORY, GROUP_CAPS, N_HOLD, REWEIGHT_BAND, VOL_FALLBACK, VOL_TARGET, EtfMomentumConfig,
)
from trading.algos.ETF_Momentum.portfolio import Portfolio
from trading.algos.ETF_Momentum.strategy import (
    annual_vol, pledge_actions, rebalance_v2, target_weights,
)

SYMS = ["ITBEES", "BANKBEES", "PHARMABEES", "AUTOBEES", "CPSEETF", "NIFTYBEES", "GOLDBEES", "MON100"]


def _closes(n=300, end="2026-09-01", drifts=None, vol=0.004, seed=1) -> pd.DataFrame:
    """Price paths with a fixed drift (strongest first) and daily noise of `vol`."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=end, periods=n)
    drifts = drifts or {s: 0.0025 - i * 0.0002 for i, s in enumerate(SYMS)}
    out = {}
    for s, d in drifts.items():
        r = d + rng.normal(0, vol, n)
        out[s] = 100 * np.exp(np.cumsum(r))
    return pd.DataFrame(out, index=idx)


def test_rules_default_is_v2_and_v1_selectable(monkeypatch):
    monkeypatch.delenv("ETF_MOMENTUM_RULES", raising=False)
    assert EtfMomentumConfig().rules == "v2"
    monkeypatch.setenv("ETF_MOMENTUM_RULES", "v1")
    assert EtfMomentumConfig().rules == "v1"


def test_monq50_is_international():
    assert CATEGORY["MONQ50"] == "International"


def test_annual_vol_and_fallback():
    s = pd.Series(100 * np.exp(np.cumsum(np.r_[0, np.tile([0.01, -0.01], 40)])))
    assert annual_vol(s) == pytest.approx(pd.Series(s).pct_change().iloc[-63:].std() * np.sqrt(252))
    assert annual_vol(s.iloc[:20]) == VOL_FALLBACK               # too few returns


def test_low_vol_targets_are_equal_slots():
    w, est, expo = target_weights(["ITBEES", "BANKBEES", "PHARMABEES"], {s: 0.10 for s in ["ITBEES", "BANKBEES", "PHARMABEES"]})
    assert all(x == pytest.approx(1 / N_HOLD) for x in w.values())
    assert expo == pytest.approx(3 / N_HOLD)


def test_group_caps_cut_the_group_and_leave_cash():
    syms = ["MON100", "MAFANG", "MONQ50", "GOLDBEES", "SILVERBEES", "ITBEES"]
    w, _, expo = target_weights(syms, {s: 0.05 for s in syms})
    intl = sum(w[s] for s in ["MON100", "MAFANG", "MONQ50"])
    gs = w["GOLDBEES"] + w["SILVERBEES"]
    assert intl == pytest.approx(GROUP_CAPS["International"])
    assert gs == pytest.approx(min(2 / N_HOLD, GROUP_CAPS["Gold_Silver"]))
    assert w["ITBEES"] == pytest.approx(1 / N_HOLD)
    assert expo < 1.0


def test_vol_target_scales_exposure_down():
    syms = SYMS[:N_HOLD]
    w, est, expo = target_weights(syms, {s: 0.40 for s in syms})
    assert est == pytest.approx(0.40)
    assert sum(w[s] * 0.40 for s in syms) == pytest.approx(VOL_TARGET)
    assert expo == pytest.approx(VOL_TARGET / 0.40)


def test_fresh_v2_rebalance_holds_top_n_within_limits():
    closes = _closes()
    as_of = closes.index[-1].date()
    p = Portfolio.new(1_000_000)
    r = rebalance_v2(p, closes, as_of)
    assert len(p.holdings) == N_HOLD
    for s, h in p.holdings.items():
        assert h.qty * h.last_price <= r.targets[s] * 1_000_000 + h.last_price
    assert r.exposure <= 1.0 + 1e-9 and r.liquid_park == pytest.approx(p.cash, abs=0.01)
    assert p.total_value() == pytest.approx(1_000_000)


def test_high_vol_parks_cash():
    closes = _closes(vol=0.03)                                   # ~48% annual vol -> exposure ~1/3
    p = Portfolio.new(1_000_000)
    r = rebalance_v2(p, closes, closes.index[-1].date())
    assert r.est_vol > VOL_TARGET
    vols = {s: annual_vol(closes[s]) for s in r.targets}
    assert sum(w * vols[s] for s, w in r.targets.items()) == pytest.approx(VOL_TARGET, rel=1e-2)
    assert r.exposure < 0.5 and p.cash > 0.5 * 1_000_000


def test_overweight_winner_is_trimmed_back():
    closes = _closes()
    as_of = closes.index[-1].date()
    p = Portfolio.new(1_000_000)
    rebalance_v2(p, closes, as_of)
    big = next(iter(p.holdings))
    h = p.holdings[big]
    extra = int(300_000 // h.last_price)                          # simulate a winner that grew
    p.cash -= extra * h.last_price; h.qty += extra
    p.cash += 300_000                                            # value unchanged overall
    p.last_rebalance = None
    r = rebalance_v2(p, closes, as_of)
    trims = [o for o in r.orders if o.reason == "Trim" and o.symbol == big]
    assert trims, r.orders
    w = p.holdings[big].qty * p.holdings[big].last_price / p.total_value()
    assert w <= r.targets[big] + REWEIGHT_BAND
    trimmed = [t for t in p.closed_trades if t["exit_reason"] == "Trim"]
    assert trimmed and trimmed[0]["qty"] == trims[0].qty


def test_small_drift_is_not_traded():
    closes = _closes()
    as_of = closes.index[-1].date()
    p = Portfolio.new(1_000_000)
    rebalance_v2(p, closes, as_of)
    r = rebalance_v2(p, closes, as_of)                            # same prices -> nothing to do
    assert r.orders == []


def test_pledge_actions_lists_sells_and_buys():
    closes = _closes()
    p = Portfolio.new(1_000_000)
    r = rebalance_v2(p, closes, closes.index[-1].date())
    a = pledge_actions(r.orders)
    assert len(a["pledge_after_settlement"]) == N_HOLD and a["unpledge_before_sell"] == []
    assert a["liquid_park_symbol"] == ["LIQUIDBEES"]


def test_portfolio_add_averages_entry_price():
    p = Portfolio.new(100_000)
    p.buy("ITBEES", "Sector", 100, 40.0, date(2026, 1, 1), 1.0)
    p.add("ITBEES", 100, 50.0)
    assert p.holdings["ITBEES"].qty == 200
    assert p.holdings["ITBEES"].entry_price == pytest.approx(45.0)
    assert p.cash == pytest.approx(100_000 - 9_000)
