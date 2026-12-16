"""ETF_Momentum: rebalance rules (must match the backtest), ledger, scheduling."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from trading.algos.ETF_Momentum import strategy as strat_mod
from trading.algos.ETF_Momentum.config import EtfMomentumConfig, MIN_HISTORY, N_HOLD
from trading.algos.ETF_Momentum.main import IST, EtfMomentumRunner
from trading.algos.ETF_Momentum.portfolio import Portfolio
from trading.algos.ETF_Momentum.strategy import (
    above_dma, is_first_trading_day_of_month, momentum_scores, rebalance,
)
from trading.common.config import TradingConfig

SYMS = ["NIFTYBEES", "GOLDBEES", "SILVERBEES", "ITBEES", "BANKBEES",
        "PHARMABEES", "AUTOBEES", "CPSEETF", "MON100"]


def _closes(n=300, end="2026-09-01", drifts=None) -> pd.DataFrame:
    """Geometric price paths, one daily drift per symbol (strongest first)."""
    idx = pd.bdate_range(end=end, periods=n)
    drifts = drifts or {s: 0.0025 - i * 0.0004 for i, s in enumerate(SYMS)}
    return pd.DataFrame({s: 100 * np.exp(d * np.arange(n)) for s, d in drifts.items()}, index=idx)


def test_score_uses_positional_lookbacks():
    closes = _closes()
    s = closes["NIFTYBEES"]
    p0 = s.iloc[-1]
    expected = sum(w * (p0 / s.iloc[-(lb + 1)] - 1) * 100
                   for lb, w in zip((21, 63, 126, 252), (0.15, 0.40, 0.30, 0.15)))
    assert momentum_scores(closes)["NIFTYBEES"] == pytest.approx(expected)


def test_short_history_is_not_scored():
    closes = _closes()
    closes.loc[closes.index[: len(closes) - MIN_HISTORY + 1], "GOLDBEES"] = np.nan
    assert "GOLDBEES" not in momentum_scores(closes)


def test_first_trading_day_of_month():
    idx = pd.DatetimeIndex(["2026-08-28", "2026-08-31", "2026-09-01", "2026-09-02"])
    assert is_first_trading_day_of_month(idx, date(2026, 9, 1))
    assert not is_first_trading_day_of_month(idx, date(2026, 9, 2))
    assert not is_first_trading_day_of_month(idx, date(2026, 9, 3))   # not a session


def test_fresh_rebalance_buys_top_n_in_whole_units():
    closes = _closes()
    as_of = closes.index[-1].date()
    p = Portfolio.new(1_000_000)
    result = rebalance(p, closes, as_of)

    assert sorted(p.holdings) == sorted(SYMS[:N_HOLD])
    assert all(o.side == "BUY" for o in result.orders)
    for h in p.holdings.values():
        assert isinstance(h.qty, int)
        assert h.qty == int((1_000_000 / N_HOLD) // h.entry_price)
        assert h.entry_price == pytest.approx(closes[h.symbol].iloc[-1])
    assert p.cash >= 0
    assert p.total_value() == pytest.approx(1_000_000)
    assert p.last_rebalance == as_of.isoformat()


def test_dma_failure_leaves_slot_empty(monkeypatch):
    closes = _closes()
    monkeypatch.setattr(strat_mod, "above_dma", lambda s: s.name != "GOLDBEES")
    p = Portfolio.new(1_000_000)
    result = rebalance(p, closes, closes.index[-1].date())
    assert "GOLDBEES" not in p.holdings
    assert SYMS[N_HOLD] not in p.holdings          # no substitution with #7
    assert len(p.holdings) == N_HOLD - 1
    assert result.skipped_below_dma == ["GOLDBEES"]


def test_above_dma():
    assert above_dma(pd.Series(np.linspace(100, 200, 250)))
    assert not above_dma(pd.Series(np.linspace(200, 100, 250)))


def _held(p: Portfolio, sym: str, entry: float, peak: float, as_of: date) -> None:
    p.buy(sym, "Sector", 10, entry, as_of, score=1.0)
    p.holdings[sym].peak = peak


def test_exit_priority_sl_then_trail_then_rotation():
    closes = _closes()
    as_of = closes.index[-1].date()
    last = closes.iloc[-1]
    p = Portfolio.new(1_000_000)
    entry_date = as_of - timedelta(days=60)
    # In the top 6 but down 20% from entry -> SL wins over everything
    _held(p, "NIFTYBEES", last["NIFTYBEES"] / 0.80, last["NIFTYBEES"] / 0.80, entry_date)
    # Up from entry but 25% off its peak -> Trail
    _held(p, "GOLDBEES", last["GOLDBEES"] * 0.9, last["GOLDBEES"] / 0.75, entry_date)
    # Healthy but ranked last -> Rotation
    _held(p, "MON100", last["MON100"] * 0.95, last["MON100"], entry_date)
    # Healthy and in the top 6 -> hold
    _held(p, "SILVERBEES", last["SILVERBEES"] * 0.95, last["SILVERBEES"], entry_date)

    result = rebalance(p, closes, as_of)
    reasons = {o.symbol: o.reason for o in result.orders if o.side == "SELL"}
    assert reasons == {"NIFTYBEES": "SL", "GOLDBEES": "Trail", "MON100": "Rotation"}
    assert "SILVERBEES" in p.holdings
    assert [t["trade_id"] for t in p.closed_trades] == [1, 2, 3]


def test_buy_capped_by_available_cash():
    closes = _closes()
    as_of = closes.index[-1].date()
    p = Portfolio.new(1_000_000)
    rebalance(p, closes, as_of)
    # Free one slot but leave far less than 1/N in cash: the re-entry is
    # sized to the cash actually available, never overdrawn.
    p.holdings.pop("NIFTYBEES")
    p.cash = 5_000.0
    result = rebalance(p, closes, as_of)
    (buy,) = [o for o in result.orders if o.side == "BUY"]
    assert buy.symbol == "NIFTYBEES"
    assert buy.qty * buy.price <= 5_000.0
    assert p.cash >= 0


def test_interest_accrues_on_idle_cash_between_rebalances():
    p = Portfolio.new(100_000)
    p.accrue_interest(date(2026, 1, 1), 0.05)
    assert p.cash == 100_000                      # first call just sets the anchor
    p.accrue_interest(date(2026, 1, 31), 0.05)
    assert p.cash == pytest.approx(100_000 * (1 + 0.05 / 365 * 30))


def test_ledger_roundtrip(tmp_path):
    closes = _closes()
    p = Portfolio.new(1_000_000)
    rebalance(p, closes, closes.index[-1].date())
    path = tmp_path / "ETF_Momentum.portfolio.json"
    p.save(path)
    q = Portfolio.load_or_new(path, 5)
    assert q.to_dict() == p.to_dict()


# ── scheduling ──────────────────────────────────────────────────────────────
def _runner(tmp_path, **overrides) -> EtfMomentumRunner:
    cfg = EtfMomentumConfig(state_file=tmp_path / "p.json", **overrides)
    return EtfMomentumRunner(TradingConfig(), cfg, "test", logging.getLogger("t"), None)


def _ist(y, m, d, hh=10, mm=0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=IST)


@pytest.fixture
def feed(monkeypatch):
    """Serve synthetic closes ending on a given date instead of yfinance."""
    from trading.algos.ETF_Momentum import market_data

    state = {}
    monkeypatch.setattr(market_data, "fetch_closes", lambda symbols, start, end: (state["closes"], []))
    return state


def test_fresh_start_waits_for_next_month(tmp_path):
    assert not _runner(tmp_path)._rebalance_due(_ist(2026, 9, 15))
    assert _runner(tmp_path, start_now=True)._rebalance_due(_ist(2026, 9, 15))


def test_not_due_again_in_same_month(tmp_path):
    r = _runner(tmp_path)
    r.portfolio.last_rebalance = "2026-09-01"
    assert not r._rebalance_due(_ist(2026, 9, 2))
    assert r._rebalance_due(_ist(2026, 10, 1))


def test_next_morning_rebalances_at_first_sessions_close(tmp_path, feed):
    """09:00-15:27 schedule: the algo is down at the close of Oct 1, so it
    rebalances on Oct 2's morning using Oct 1's close -- same as the backtest."""
    feed["closes"] = _closes(end="2026-10-01")
    r = _runner(tmp_path)
    r.on_tick(_ist(2026, 10, 2, 9, 5))
    assert r.portfolio.last_rebalance == "2026-10-01"
    assert len(r.portfolio.holdings) == N_HOLD
    for h in r.portfolio.holdings.values():
        assert h.entry_date == "2026-10-01"
        assert h.entry_price == pytest.approx(feed["closes"][h.symbol].iloc[-1])
    assert r._next_rebalance_check == _ist(2026, 10, 2, 16, 0)
    assert not r._rebalance_due(_ist(2026, 10, 5))


def test_todays_bar_ignored_before_close(tmp_path, feed):
    """Oct 1 at 14:00: today's bar is still forming, so the signal day is
    Sep 30 -- not a first trading day, nothing happens yet."""
    feed["closes"] = _closes(end="2026-10-01")
    r = _runner(tmp_path)
    r.on_tick(_ist(2026, 10, 1, 14, 0))
    assert r.portfolio.last_rebalance is None
    assert not r.portfolio.holdings
    assert r._next_rebalance_check == _ist(2026, 10, 1, 16, 0)
    r.on_tick(_ist(2026, 10, 1, 16, 5))              # 24/7 box: same evening
    assert r.portfolio.last_rebalance == "2026-10-01"


def test_active_portfolio_waits_for_new_month_close(tmp_path, feed):
    feed["closes"] = _closes(end="2026-10-01")
    r = _runner(tmp_path)
    r.portfolio.last_rebalance = "2026-09-01"
    r.on_tick(_ist(2026, 10, 1, 9, 5))               # signal day Sep 30: already done
    assert r.portfolio.last_rebalance == "2026-09-01"


def test_missed_first_session_catches_up_at_latest_close(tmp_path, feed):
    feed["closes"] = _closes(end="2026-10-07")
    r = _runner(tmp_path)
    r.portfolio.last_rebalance = "2026-09-01"
    r.on_tick(_ist(2026, 10, 8, 9, 5))
    assert r.portfolio.last_rebalance == "2026-10-07"


def test_report_holdings_stop_levels_and_orders(tmp_path, capsys):
    from datetime import date as _d
    from trading.algos.ETF_Momentum import report
    p = Portfolio.new(1_000_000)
    p.buy("GOLDBEES", "Gold_Silver", 1000, 100.0, _d(2026, 9, 1), 12.3)
    p.buy("ITBEES", "Sector", 2000, 50.0, _d(2026, 9, 1), 10.0)
    h = p.holdings["GOLDBEES"]; h.peak = 140.0; h.last_price = 130.0
    p.holdings["ITBEES"].last_price = 45.0
    p.sell("ITBEES", 45.0, _d(2026, 10, 1), "Rotation")
    p.buy("NIFTYBEES", "Broad_Equity", 300, 290.0, _d(2026, 10, 1), 8.0)
    p.last_rebalance = "2026-10-01"
    f = tmp_path / "ledger.json"; p.save(f)
    led = report.load(f)
    rows = {r["symbol"]: r for r in report.holdings_rows(led)}
    assert rows["GOLDBEES"]["stop_level"] == 85.0 and rows["GOLDBEES"]["trail_level"] == 112.0
    assert rows["GOLDBEES"]["exit_level"] == 112.0 and rows["GOLDBEES"]["exit_type"] == "Trail"
    s = report.summary(led)
    assert s["realised"] == -10000 and s["closed_trades"] == 1 and s["positions"] == 2
    orders = report.last_rebalance_orders(led)
    assert any(o.startswith("SELL ITBEES") for o in orders) and any(o.startswith("BUY  NIFTYBEES") for o in orders)
    assert report.main(["--file", str(f), "--csv", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "holdings.csv").exists() and "GOLDBEES" in capsys.readouterr().out


def test_dashboard_split_unrealised_live_vs_realised_day():
    """Live P&L (heartbeat) = open holdings vs entry; Day P&L (daily history) = positions closed that day."""
    p = Portfolio(initial_capital=100000.0, cash=100000.0)
    d0, d1 = date(2026, 12, 1), date(2026, 12, 16)
    p.buy("NIFTYBEES", "Equity", 100, 250.0, d0, 1.0)
    p.buy("GOLDBEES", "Gold", 200, 60.0, d0, 1.0)
    p.holdings["NIFTYBEES"].last_price = 260.0              # +1,000 open
    p.sell("GOLDBEES", 63.0, d1, "EXIT")                   # +600 booked on 16 Dec
    assert p.unrealised_total() == pytest.approx(1000.0)
    assert p.realised_on(d1.isoformat()) == pytest.approx(600.0) and p.realised_on("2026-12-15") == 0.0
