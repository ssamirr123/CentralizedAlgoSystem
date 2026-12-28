"""
Pure strategy logic for MCX_Gold_Straddle (no broker, no clock): ATM pick, per-leg stops, exit, P&L at last price and at
quotes. main.py feeds it quotes; the tests feed it made-up quotes.
"""
from __future__ import annotations

from datetime import datetime, timedelta


def option_charges(price: float, side: str, mult: float, lots: int) -> float:
    """MCX option charges for one order (as the M7/M14 backtest): brokerage 20, exchange 0.0418% + SEBI of premium,
    CTT 0.05% of premium on sells, stamp 0.003% on buys, GST 18% on brokerage + exchange + SEBI. No slippage here."""
    prem = price * mult * lots
    fees = prem * 0.000418 + prem * 1e-6
    return 20 + fees + (prem * 0.0005 if side == "S" else prem * 0.00003) + 0.18 * (20 + fees)


def spread_pct(q: dict | None):
    """Bid-ask spread as % of the mid (None if either side is missing)."""
    if not q or not q.get("bid") or not q.get("ask") or q["ask"] < q["bid"]:
        return None
    mid = (q["bid"] + q["ask"]) / 2
    return 100.0 * (q["ask"] - q["bid"]) / mid if mid > 0 else None


def traded_recently(q: dict | None, now: datetime, minutes: int) -> bool:
    return bool(q and q.get("ltp") and q.get("trade_ts") and now - timedelta(minutes=minutes) <= q["trade_ts"] <= now + timedelta(minutes=1))


def pick_atm(chain: dict, quotes: dict, now: datetime, liquidity_min: int):
    """chain {(strike, opt): {token,...}}, quotes {token: quote}. Returns (strike, reason): the strike with the smallest
    |CE - PE| among strikes whose CE and PE both traded within `liquidity_min` minutes (ties -> lower strike)."""
    best = None
    for (k, opt), row in chain.items():
        if opt != "CE" or (k, "PE") not in chain:
            continue
        qc, qp = quotes.get(row["token"]), quotes.get(chain[(k, "PE")]["token"])
        if not (traded_recently(qc, now, liquidity_min) and traded_recently(qp, now, liquidity_min)):
            continue
        d = abs(qc["ltp"] - qp["ltp"])
        if best is None or d < best[0] or (d == best[0] and k < best[1]):
            best = (d, k)
    return (best[1], "ok") if best else (None, "no ATM pair traded in the last hour")


class Book:
    """Today's legs. Each leg: opt, strike, symbol, token, qty, entry (+bid/ask/ts), sl, open, exit (+bid/ask/ts), why."""

    def __init__(self, sl_mult: float, mult: float, lots: int, strategy: str = "gold_straddle"):
        self.sl_mult, self.mult, self.lots, self.strategy = sl_mult, mult, lots, strategy
        self.legs: list[dict] = []
        self.entered = False
        self.skip_reason = None

    def open_legs(self):
        return [l for l in self.legs if l["open"]]

    def enter(self, rows: list[dict], quotes: dict, ts: datetime):
        """SELL each option at its last traded price; stop = sl_mult x entry."""
        for row in rows:
            q = quotes[row["token"]]
            self.legs.append(dict(strategy=self.strategy, mult=self.mult, lots=self.lots, opt=row["opt"], strike=row["strike"], symbol=row["symbol"], token=row["token"],
                                  qty=self.mult * self.lots, entry=q["ltp"], entry_bid=q.get("bid"), entry_ask=q.get("ask"),
                                  entry_ts=ts.isoformat(timespec="seconds"), sl=round(q["ltp"] * self.sl_mult, 2), open=True,
                                  exit=None, exit_bid=None, exit_ask=None, exit_ts=None, why=None))
        self.entered = True
        return self.legs

    def _close(self, leg, q, ts, why):
        leg.update(open=False, exit=q["ltp"], exit_bid=q.get("bid"), exit_ask=q.get("ask"), exit_ts=ts.isoformat(timespec="seconds"), why=why)
        return leg

    def check_stops(self, quotes: dict, ts: datetime) -> list[dict]:
        """On a 1-minute close: buy back every open leg whose last price >= its stop. Returns the closed legs."""
        out = []
        for leg in self.open_legs():
            q = quotes.get(leg["token"])
            if q and q.get("ltp") and q["ltp"] >= leg["sl"]:
                out.append(self._close(leg, q, ts, "SL"))
        return out

    def close_all(self, quotes: dict, ts: datetime, why: str = "TIME_2329") -> list[dict]:
        """Buy back every open leg at its last price (a leg with no fresh quote uses its last known price)."""
        out = []
        for leg in self.open_legs():
            q = quotes.get(leg["token"]) or {}
            if not q.get("ltp"):
                q = dict(ltp=leg.get("last_ltp") or leg["entry"], bid=None, ask=None)
                why_ = why + "_NOQUOTE"
            else:
                why_ = why
            out.append(self._close(leg, q, ts, why_))
        return out

    def mark(self, quotes: dict):
        for leg in self.open_legs():
            q = quotes.get(leg["token"])
            if q and q.get("ltp"):
                leg["last_ltp"] = q["ltp"]

    def mtm(self) -> float:
        return sum((l["entry"] - (l.get("last_ltp") or l["entry"])) * l["qty"] for l in self.open_legs())

    def to_dict(self):
        return dict(legs=self.legs, entered=self.entered, skip_reason=self.skip_reason)

    def restore(self, d: dict | None):
        if d:
            self.legs = d.get("legs") or []; self.entered = bool(d.get("entered")); self.skip_reason = d.get("skip_reason")


def leg_pnl(leg: dict, mult: float, lots: int) -> dict:
    """Closed leg -> P&L at last traded price (like the backtest, before slippage) and at quotes (sell at bid, buy at ask)."""
    qty = leg["qty"]
    ch = option_charges(leg["entry"], "S", mult, lots) + option_charges(leg["exit"], "B", mult, lots)
    gross = (leg["entry"] - leg["exit"]) * qty
    out = dict(gross_ltp=round(gross, 2), charges=round(ch, 2), net_ltp=round(gross - ch, 2), gross_quotes=None, net_quotes=None, spread_cost=None)
    if leg.get("entry_bid") and leg.get("exit_ask"):
        gq = (leg["entry_bid"] - leg["exit_ask"]) * qty
        chq = option_charges(leg["entry_bid"], "S", mult, lots) + option_charges(leg["exit_ask"], "B", mult, lots)
        out.update(gross_quotes=round(gq, 2), net_quotes=round(gq - chq, 2), spread_cost=round(gross - gq, 2))
    return out
