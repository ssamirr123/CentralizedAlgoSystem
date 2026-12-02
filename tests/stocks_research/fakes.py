"""Deterministic fake fetcher + raw-fundamentals builders (no network)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def bars(n: int = 60, trend: float = 0.5, last_volume_mult: float = 3.0, base_volume: float = 1_000_000,
         start: float = 100.0) -> pd.DataFrame:
    idx = pd.bdate_range("2026-08-03", periods=n)
    rng = np.random.default_rng(7)
    close = start + np.cumsum(trend + rng.normal(0, 0.3, n))
    vol = np.full(n, base_volume)
    vol[-1] = base_volume * last_volume_mult
    return pd.DataFrame({"Close": close, "Volume": vol}, index=idx)


def great_raw(**over) -> dict:
    """A company that passes every metric and is improving."""
    raw = {
        "name": "Great Co", "sector": "Industrials", "industry": "Specialty Machinery", "currency": "INR",
        "pe": 15.0,
        "annual": {
            "revenue": [1000, 1200, 1450, 1750],
            "operating_income": [200, 250, 310, 390],
            "ebit": [200, 250, 310, 390],
            "net_income": [130, 165, 210, 270],
            "interest_expense": [10, 10, 10, 10],
            "total_debt": [200, 180, 150, 120],
            "equity": [800, 900, 1000, 1100],
            "total_assets": [1300, 1400, 1500, 1600],
            "current_assets": [600, 700, 800, 900],
            "current_liabilities": [300, 320, 330, 340],
        },
        "ttm": {"revenue": 1950, "revenue_prev": 1600, "net_income": 310, "net_income_prev": 240},
    }
    raw.update(over)
    return raw


def weak_raw() -> dict:
    return {
        "name": "Weak Co", "sector": "Basic Materials", "industry": "Steel", "pe": 60.0,
        "annual": {
            "revenue": [1000, 980, 990, 1000], "operating_income": [50, 40, 45, 40], "ebit": [50, 40, 45, 40],
            "net_income": [20, 10, 15, 12], "interest_expense": [30, 30, 30, 30],
            "total_debt": [900, 950, 1000, 1100], "equity": [500, 490, 480, 470],
            "total_assets": [2000, 2050, 2100, 2200], "current_assets": [300, 300, 300, 300],
            "current_liabilities": [400, 400, 400, 400],
        },
        "ttm": {},
    }


class FakeFetcher:
    def __init__(self, universe=None, price_map=None, fund_map=None):
        self.universe = universe or []
        self.price_map = price_map or {}
        self.fund_map = fund_map or {}
        self.fund_calls: list[str] = []

    def universe_nse(self):
        return self.universe

    def prices(self, syms):
        return {s: self.price_map[s] for s in syms if s in self.price_map}

    def fundamentals(self, sym):
        self.fund_calls.append(sym)
        return self.fund_map.get(sym)

    def search(self, query, market, limit=10):
        from trading.stocks_research.fetchers import match_universe
        if market == "NSE":
            return match_universe(self.universe, query, limit)
        return [{"ticker": "MSFT", "yahoo_symbol": "MSFT", "name": "Microsoft Corporation", "exchange": "NASDAQ",
                 "type": "EQUITY"}] if "micro" in query.lower() else []
