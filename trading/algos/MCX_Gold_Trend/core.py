"""
Pure strategy logic for MCX_Gold_Trend (no broker, no clock). The live loop and
tools/replay.py both feed it the same 1-minute bars, so the replay check proves
the live rules equal the backtest (COMMODITY/MCX_C5_RESEARCH, M3 rules in the
M6 W3 window: 09:00-23:30, flat at 23:30).

Rules
  * 1-hour candles = calendar hours of the 1-minute bars (09:00, 10:00, ...),
    RSI(14) and ATR(14) with Wilder smoothing on every hourly candle
    (continuous across days and contract rolls - see shift()).
  * Long setup: RSI crosses above 60. Short: crosses below 40. Signals are ignored
    for the first WARMUP_BARS hourly candles.
  * Entry level: signal-candle high + ATR/2 (long) / low - ATR/2 (short), rounded
    away from price to ROUND. Fills when a later 1-minute bar's range contains it,
    at the level. R = 2 x ATR rounded up; stop = entry -/+ R.
  * Ladder: when price reaches entry + k*R the stop moves to entry + (k-1)*R.
    The stop (1-minute high/low) is the only exit inside the window.
  * Window [WS, WE): signals only from hourly candles that close inside the window
    and before WE-1; the pending order lives only inside the window; at the first
    bar outside the window an open position exits at the previous bar's close.
"""
from __future__ import annotations

import math
from datetime import datetime


def _rup(x, u):
    return math.ceil(x / u) * u


def _rdn(x, u):
    return math.floor(x / u) * u


class GoldTrendCore:
    def __init__(self, ws=540, we=1410, rsi_n=14, atr_n=14, up=60.0, dn=40.0, rnd=10.0, tick=1.0, warmup_bars=220):
        self.ws, self.we = ws, we
        self.rsi_n, self.atr_n, self.up, self.dn = rsi_n, atr_n, up, dn
        self.rnd, self.tick, self.warmup = rnd, tick, warmup_bars
        # hourly aggregation + Wilder state
        self.hkey = None; self.h = None              # current hour key, [o, h, l, c]
        self.nh = 0                                  # hourly candles completed
        self.prev_c = None; self.ru = None; self.rd = None; self.atr = None; self.rsi = None
        self.hour_done = False
        # last processed bar
        self.i = -1; self.last_c = None; self.last_tod = None
        # trading state
        self.pend = None; self.pos = None
        self.trading = True                          # False during the history warm-up (indicators only)

    # ---------------- helpers ----------------
    def in_window(self, tod: int) -> bool:
        return self.ws <= tod < self.we

    @staticmethod
    def _hour_key(ts: datetime):
        return (ts.year, ts.month, ts.day, ts.hour)

    def _complete_hour(self, tod_at_end: int, idx_at_end: int, events: list):
        """Close the current hourly candle, update RSI/ATR, act on a signal (as the backtest does at the hour's last bar)."""
        o, h, l, c = self.h
        if self.prev_c is None:                       # first candle: pandas ewm(adjust=False) starts at the first value
            up = dn = 0.0; tr = h - l
            self.ru, self.rd, self.atr = up, dn, tr
        else:
            d = c - self.prev_c; up = max(d, 0.0); dn = max(-d, 0.0)
            tr = max(h - l, abs(h - self.prev_c), abs(l - self.prev_c))
            a, b = 1.0 / self.rsi_n, 1.0 / self.atr_n
            self.ru += a * (up - self.ru); self.rd += a * (dn - self.rd); self.atr += b * (tr - self.atr)
        prev_rsi = self.rsi
        self.rsi = 100.0 - 100.0 / (1.0 + self.ru / (self.rd if self.rd != 0 else 1e-12))
        self.prev_c = c; self.nh += 1; self.hour_done = True
        sig = 0
        if prev_rsi is not None and self.nh > self.warmup:
            if prev_rsi <= self.up < self.rsi: sig = 1
            elif prev_rsi >= self.dn > self.rsi: sig = -1
        if sig and self.trading and self.in_window(tod_at_end) and tod_at_end < self.we - 1:
            if self.pos is None:
                a = self.atr; R = _rup(2 * a, self.rnd)
                lv = _rup(h + a / 2, self.rnd) if sig == 1 else _rdn(l - a / 2, self.rnd)
                self.pend = dict(dir=sig, level=lv, R=R, frm=idx_at_end)
                events.append(dict(type="PENDING", dir=sig, level=lv, R=R, rsi=round(self.rsi, 2), atr=round(a, 2)))

    # ---------------- main entry ----------------
    def on_bar(self, ts: datetime, o: float, h: float, l: float, c: float) -> list[dict]:
        """Process one completed 1-minute bar. Returns events: PENDING / CANCEL / ENTRY / EXIT / LADDER."""
        events: list[dict] = []
        tod = ts.hour * 60 + ts.minute
        hk = self._hour_key(ts)
        # an hour whose last (:59) bar was missing completes now, before this bar is traded (= backtest's last bar of that hour)
        if self.hkey is not None and hk != self.hkey and not self.hour_done:
            self._complete_hour(self.last_tod, self.i, events)
        if hk != self.hkey:
            self.hkey = hk; self.h = [o, h, l, c]; self.hour_done = False
        else:
            self.h[1] = max(self.h[1], h); self.h[2] = min(self.h[2], l); self.h[3] = c
        self.i += 1; i = self.i
        if not self.trading:
            pass
        elif not self.in_window(tod):
            if self.pos is not None:
                events.append(self._exit(self.last_c - self.pos["dir"] * self.tick, "EOW", ts, prev=True))
            if self.pend is not None:
                events.append(dict(type="CANCEL", reason="window")); self.pend = None
        else:
            if self.pos is not None:
                p = self.pos; dr, st = p["dir"], p["stop"]
                if (dr == 1 and l <= st) or (dr == -1 and h >= st):
                    px = (min(o, st) if dr == 1 else max(o, st)) - dr * self.tick
                    events.append(self._exit(px, "SL" if p["k"] == 0 else f"TRAIL{p['k']}", ts))
                else:
                    fav = (h - p["entry"]) if dr == 1 else (p["entry"] - l)
                    k = int(math.floor(fav / p["R"] + 1e-9))
                    if k > p["k"]:
                        p["k"] = k; p["stop"] = p["entry"] + dr * (k - 1) * p["R"]
                        events.append(dict(type="LADDER", k=k, stop=p["stop"]))
            if self.pos is None and self.pend is not None and i > self.pend["frm"]:
                lv = self.pend["level"]
                if l <= lv <= h:
                    dr = self.pend["dir"]; R = self.pend["R"]
                    self.pos = dict(dir=dr, entry=lv, R=R, stop=lv - dr * R, k=0, entry_ts=ts.isoformat())
                    self.pend = None
                    events.append(dict(type="ENTRY", dir=dr, price=lv, R=R, stop=self.pos["stop"], ts=ts.isoformat()))
        self.last_c = c; self.last_tod = tod
        if ts.minute == 59:
            self._complete_hour(tod, i, events)
        return events

    def force_window_end(self, ts: datetime) -> list[dict]:
        """Wall clock passed WE without a bar arriving: same exit as the backtest (previous close - 1 tick)."""
        ev = []
        if self.pos is not None and self.last_c is not None:
            ev.append(self._exit(self.last_c - self.pos["dir"] * self.tick, "EOW", ts, prev=True))
        if self.pend is not None:
            ev.append(dict(type="CANCEL", reason="window")); self.pend = None
        return ev

    def _exit(self, px, why, ts, prev=False):
        p = self.pos; self.pos = None
        return dict(type="EXIT", dir=p["dir"], entry=p["entry"], price=px, why=why, k=p["k"], R=p["R"],
                    entry_ts=p["entry_ts"], ts=ts.isoformat(), at_prev_bar=prev)

    def shift(self, gap: float):
        """Contract roll: add the price gap (new - old contract) to every stored price so RSI/ATR stay continuous
        (the same additive back-adjustment the backtest uses). Only called while flat."""
        if self.prev_c is not None: self.prev_c += gap
        if self.h is not None: self.h = [x + gap for x in self.h]
        if self.last_c is not None: self.last_c += gap
        if self.pend is not None: self.pend = None

    def restore(self, pend, pos):
        """Resume today's pending entry / open position after a restart (from runtime/state.json).
        The pending order's 'frm' bar index belongs to the previous process; the warm-up has just rebuilt
        self.i from a fresh history window, so an old 'frm' can be far ahead of self.i and would block the
        fill for hours (16 Dec 2026: ~360 bars). Re-anchor it so the order can fill from the next live bar."""
        self.pos = pos
        self.pend = dict(pend, frm=self.i) if pend else None

    # ---------------- persistence ----------------
    _KEYS = ("hkey", "h", "nh", "prev_c", "ru", "rd", "atr", "rsi", "hour_done", "i", "last_c", "last_tod", "pend", "pos")

    def to_state(self) -> dict:
        return {k: getattr(self, k) for k in self._KEYS}

    def load_state(self, st: dict):
        for k in self._KEYS:
            if k in st:
                v = st[k]
                setattr(self, k, tuple(v) if k == "hkey" and v is not None else v)
