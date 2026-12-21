"""
Paper portfolio ledger, persisted to trading/data/Stock_Momentum.portfolio.json.

Same design as ETF_Momentum's ledger (atomic writes, reloaded on start), plus
paper delivery charges (STT, stamp, exchange, DP, slippage) taken from cash on
every fill so the paper run is comparable with the costed backtest.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from trading.algos.Stock_Momentum.config import (
    DP_PER_SELL, EXCHANGE, GST, SEBI, SLIPPAGE, STAMP_BUY, STT,
)


def order_charges(value: float, side: str) -> float:
    """Rupee charges for one delivery order of `value` (side "BUY"/"SELL"), slippage included."""
    ex, sebi = value * EXCHANGE, value * SEBI
    c = value * STT + ex + sebi + GST * (ex + sebi) + value * SLIPPAGE
    return c + (value * STAMP_BUY if side == "BUY" else DP_PER_SELL)


@dataclass
class Holding:
    symbol: str
    sector: str
    qty: int
    entry_price: float
    entry_date: str
    last_price: float
    prev_close: float
    score_at_entry: float | None = None

    @property
    def cost(self) -> float:
        return self.qty * self.entry_price

    @property
    def value(self) -> float:
        return self.qty * self.last_price

    @property
    def unrealised_pnl(self) -> float:
        return self.value - self.cost


@dataclass
class Portfolio:
    initial_capital: float
    cash: float
    holdings: dict[str, Holding] = field(default_factory=dict)
    closed_trades: list[dict] = field(default_factory=list)
    charges_paid: float = 0.0
    last_rebalance: str | None = None
    last_accrual: str | None = None
    market_filter_on: bool | None = None       # True = stocks allowed at the last rebalance
    next_trade_id: int = 1

    @classmethod
    def new(cls, initial_capital: float) -> "Portfolio":
        return cls(initial_capital=initial_capital, cash=float(initial_capital))

    # ── valuation ────────────────────────────────────────────────────────────
    def holdings_value(self, exclude: str | None = None) -> float:
        return sum(h.value for s, h in self.holdings.items() if s != exclude)

    def total_value(self) -> float:
        return self.cash + self.holdings_value()

    def unrealised_total(self) -> float:
        return sum(h.unrealised_pnl for h in self.holdings.values())

    def realised_on(self, iso_day: str) -> float:
        return sum(float(t.get("pnl_inr") or 0.0) for t in self.closed_trades if t.get("exit_date") == iso_day)

    def day_pnl(self) -> float:
        return sum(h.qty * (h.last_price - h.prev_close) for h in self.holdings.values())

    # ── cash ─────────────────────────────────────────────────────────────────
    def accrue_interest(self, as_of: date, rate: float) -> float:
        interest = 0.0
        if self.last_accrual is not None:
            days = (as_of - date.fromisoformat(self.last_accrual)).days
            if days > 0:
                interest = self.cash * rate / 365 * days
                self.cash += interest
        self.last_accrual = as_of.isoformat()
        return interest

    # ── trades (charges come out of cash) ────────────────────────────────────
    def affordable_qty(self, price: float, budget: float) -> int:
        """Whole shares whose cost plus buy charges fit in min(budget, cash)."""
        cap = min(budget, self.cash)
        q = int(cap // (price * (1 + STT + STAMP_BUY + SLIPPAGE + 0.0001)))
        while q > 0 and q * price + order_charges(q * price, "BUY") > self.cash + 1e-6:
            q -= 1
        return max(q, 0)

    def buy(self, symbol: str, sector: str, qty: int, price: float, as_of: date, score: float | None) -> float:
        qty, price = int(qty), float(price)
        value = qty * price
        fee = order_charges(value, "BUY")
        if qty <= 0 or value + fee > self.cash + 1e-6:
            raise ValueError(f"cannot buy {qty} {symbol} @ {price}: cash {self.cash:.2f}")
        self.cash -= value + fee
        self.charges_paid += fee
        if symbol in self.holdings:                      # top-up (gold sleeve)
            h = self.holdings[symbol]
            h.entry_price = (h.entry_price * h.qty + value) / (h.qty + qty)
            h.qty += qty
            h.last_price = price
        else:
            self.holdings[symbol] = Holding(symbol, sector, qty, price, as_of.isoformat(), price, price,
                                            None if score is None else float(score))
        return fee

    def sell(self, symbol: str, qty: int | None, price: float, as_of: date, reason: str) -> dict:
        """Sell qty shares (all if None or >= held). Returns the closed-trade record."""
        price = float(price)
        h = self.holdings[symbol]
        q = h.qty if qty is None or qty >= h.qty else qty
        proceeds = q * price
        fee = order_charges(proceeds, "SELL")
        self.cash += proceeds - fee
        self.charges_paid += fee
        cost = q * h.entry_price
        trade = {
            "trade_id": self.next_trade_id, "symbol": symbol, "sector": h.sector,
            "entry_date": h.entry_date, "exit_date": as_of.isoformat(),
            "entry_price": h.entry_price, "exit_price": price, "qty": q,
            "cost": cost, "proceeds": proceeds, "charges_on_exit": round(fee, 2),
            "pnl_inr": proceeds - cost - fee, "pnl_pct": (price / h.entry_price - 1) * 100,
            "hold_days": (as_of - date.fromisoformat(h.entry_date)).days, "exit_reason": reason,
            "momentum_score_at_entry": h.score_at_entry,
        }
        self.closed_trades.append(trade)
        self.next_trade_id += 1
        if q >= h.qty:
            del self.holdings[symbol]
        else:
            h.qty -= q
            h.last_price = price
        return trade

    # ── persistence ──────────────────────────────────────────────────────────
    def to_dict(self) -> dict:
        d = asdict(self)
        d["holdings"] = {k: asdict(v) for k, v in self.holdings.items()}
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Portfolio":
        d = dict(d)
        d["holdings"] = {k: Holding(**v) for k, v in d.get("holdings", {}).items()}
        return cls(**d)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2))
        os.replace(tmp, path)

    @classmethod
    def load_or_new(cls, path: Path, initial_capital: float) -> "Portfolio":
        if path.exists():
            return cls.from_dict(json.loads(path.read_text()))
        return cls.new(initial_capital)
