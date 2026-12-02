from __future__ import annotations

import pandas as pd
import pytest

from trading.stocks_research import scoring, technicals
from trading.stocks_research.fetchers import parse_nifty500_csv, statements_to_raw

from .fakes import bars, great_raw, weak_raw


def test_great_company_scores_ten():
    r = scoring.score_raw(great_raw())
    assert r.kind == "non_financial"
    assert r.of == 10 and r.coverage == 10
    assert r.score == 10.0 and r.band == "Exceptional"


def test_weak_company_avoid():
    r = scoring.score_raw(weak_raw())
    assert r.score < 6.5 and r.band == "Avoid"


def test_half_point_when_healthy_but_worse_than_baseline():
    v = scoring.MetricValue(baseline=25.0, latest=20.0)
    assert scoring.pair_points(v, lambda x: x >= 15) == 0.5
    assert scoring.pair_points(scoring.MetricValue(25, 30), lambda x: x >= 15) == 1.0
    assert scoring.pair_points(scoring.MetricValue(10, 30), lambda x: x >= 15) == 0.5  # improved into health
    assert scoring.pair_points(scoring.MetricValue(None, 30), lambda x: x >= 15) is None


def test_lower_is_better_for_debt():
    assert scoring.pair_points(scoring.MetricValue(0.5, 0.3), lambda x: x <= 1, higher_is_better=False) == 1.0
    assert scoring.pair_points(scoring.MetricValue(0.3, 0.5), lambda x: x <= 1, higher_is_better=False) == 0.5


def test_peg_bands():
    assert scoring.peg_points(scoring.MetricValue(None, 0.8)) == 1.0
    assert scoring.peg_points(scoring.MetricValue(None, 1.4)) == 0.5
    assert scoring.peg_points(scoring.MetricValue(None, 3)) == 0.0


def test_bank_uses_five_metrics_and_bank_roa():
    raw = great_raw(sector="Financial Services", industry="Banks - Regional")
    raw["annual"]["total_assets"] = [10000, 11000, 12000, 13000]  # ROA ~1.3-2.1%
    r = scoring.score_raw(raw)
    assert r.kind == "bank" and r.of == 5
    assert r.points["roa"] is not None and r.points["roa"] > 0


def test_missing_data_counts_zero_and_is_reported():
    raw = great_raw()
    raw["annual"]["current_assets"] = [None] * 4
    r = scoring.score_raw(raw)
    assert r.points["current_ratio"] is None and r.coverage == 9
    assert r.score == 9.0 and any("Current ratio" in n for n in r.notes)


def test_negative_equity_fails_debt():
    raw = great_raw()
    raw["annual"]["equity"] = [-10, -5, 5, -1]
    r = scoring.score_raw(raw)
    assert r.points["debt_equity"] == 0.0


def test_rsi_bounds_and_trend():
    up = list(range(1, 40))
    assert technicals.rsi_wilder(up) == 100.0
    down = list(range(40, 1, -1))
    assert technicals.rsi_wilder(down) == pytest.approx(0.0, abs=1e-9)
    assert technicals.rsi_wilder([1, 2, 3]) is None


def test_rsi_matches_reference_value():
    # Classic Wilder example series (Welles Wilder / StockCharts) -> RSI ~70.5 at bar 15
    close = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08,
             45.89, 46.03, 45.61, 46.28, 46.28]
    assert technicals.rsi_wilder(close) == pytest.approx(70.46, abs=0.6)


def test_volume_ratio_excludes_last_bar():
    v = [100] * 20 + [300]
    last, avg, ratio = technicals.volume_ratio(v)
    assert (last, avg, ratio) == (300, 100, 3.0)
    assert technicals.volume_ratio([100] * 10) is None


def test_compute_technicals():
    t = technicals.compute(bars(trend=0.5, last_volume_mult=2.5))
    assert t is not None and t.volume_ratio == pytest.approx(2.5) and t.rsi > 50
    assert technicals.compute(bars(n=20)) is None


def test_parse_nifty500_csv_keeps_eq_only():
    text = "Company Name,Industry,Symbol,Series,ISIN Code\nReliance Industries Ltd.,Oil Gas,RELIANCE,EQ,INE002A01018\nX,Y,ZZZ,BE,IN1\n"
    rows = parse_nifty500_csv(text)
    assert rows == [{"symbol": "RELIANCE", "name": "Reliance Industries Ltd.", "industry": "Oil Gas"}]


def test_statements_to_raw_aligns_years_and_ttm():
    cols = [pd.Timestamp(f"{y}-03-31") for y in (2026, 2025, 2024, 2023)]  # yfinance: newest first
    inc = pd.DataFrame({c: [1000 + i, 100 + i, 120 + i, 80 + i, 5] for i, c in enumerate(reversed(cols))},
                       index=["Total Revenue", "Operating Income", "EBIT", "Net Income", "Interest Expense"])
    bal = pd.DataFrame({c: [50, 500, 900, 400, 200] for c in cols},
                       index=["Total Debt", "Stockholders Equity", "Total Assets", "Current Assets", "Current Liabilities"])
    q = pd.DataFrame({pd.Timestamp(f"2025-{m:02d}-28"): [100, 10] for m in range(1, 9)},
                     index=["Total Revenue", "Net Income"])
    raw = statements_to_raw({"trailingPE": "20.5", "longName": "T"}, inc, bal, q)
    assert raw["years"] == ["2023-03", "2024-03", "2025-03", "2026-03"]
    assert raw["annual"]["revenue"] == [1000, 1001, 1002, 1003]
    assert raw["annual"]["equity"] == [500, 500, 500, 500]
    assert raw["ttm"] == {"revenue_prev": 400, "revenue": 400, "net_income_prev": 40, "net_income": 40}
    assert raw["pe"] == 20.5
