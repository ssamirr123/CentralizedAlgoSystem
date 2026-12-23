"""
NIFTY 12-delta strangle, 2 sessions before expiry, held to expiry, 25-delta stop
(research: NIFTY_DTE_EDGE_RESEARCH REGISTRY P111 row B, code p111_delta12_dte2.py; source: Arun's live
"Nifty 2 Days to Expiry 12 Delta Positional" - his version has no stop, the stop is our addition).
Backtest Jan 2021 - Dec 2026, 1 lot: +Rs1.61L over 310 expiries, t 5.50, every year positive, worst expiry -Rs10.4k,
MDD -Rs17.9k. Tuesday-expiry era (Sep 2025 ->) weaker: +Rs27.5k on 67 expiries (t 1.34) - judge the paper run on it.
With NEP: return / worst fall 25.7 -> 28.2, weekly corr -0.20.

DTE2 (two trading sessions before the nearest weekly expiry):
  09:20 close  sell the CE above spot and the PE below spot whose Black-76 delta is nearest 0.12 (price >= 0.50)
every 1-min close, overnight included   leg |delta| >= 0.25 -> exit that leg
  (delta from the option's own price: F = spot, trading-time to expiry 15:30, IV solved each minute)
expiry day 15:20 close   exit whatever is still open
"""
from __future__ import annotations

import math
from datetime import date

import config
from strategies.base import Strategy

NMIN, YEAR_MIN = 375, 375 * 252


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _black(F, K, T, sig, cp):
    sd = sig * math.sqrt(max(T, 1e-9))
    d1 = (math.log(F / K) + 0.5 * sd * sd) / sd
    return cp * (F * _ncdf(cp * d1) - K * _ncdf(cp * (d1 - sd))), d1


def option_delta(price, F, K, T, cp, lo=0.01, hi=3.0, it=60):
    """|delta| of an option from its own price (Black-76, undiscounted); None if no valid IV (as research common.implied_vol)."""
    if price is None or F is None or T <= 0 or price <= max(cp * (F - K), 0.0) + 0.05:
        return None
    a, b = lo, hi
    for _ in range(it):
        mid = 0.5 * (a + b)
        if _black(F, K, T, mid, cp)[0] > price:
            b = mid
        else:
            a = mid
    iv = 0.5 * (a + b)
    if iv >= hi * 0.99:
        return None
    d1 = _black(F, K, T, iv, cp)[1]
    return abs(_ncdf(d1) if cp > 0 else _ncdf(d1) - 1.0)


def tau_years(sessions_left: int, minute: int) -> float:
    """Trading-time to expiry (expiry at 15:30 of expiry day), as research common.tau_years."""
    return (sessions_left * NMIN + (NMIN - minute)) / YEAR_MIN


class Delta12Dte2(Strategy):
    name = "delta12_dte2"

    def on_minute(self, ctx) -> None:
        p = self.p
        m = ctx.minute
        st = ctx.sstate(self.name)
        today = ctx.today.isoformat()
        if st.get("day") != today:
            st.clear()
            st["day"] = today

        # ---- manage open legs (DTE2 09:20 -> expiry 15:20), overnight included ----
        spot = None
        for leg in ctx.open_legs(self.name):
            exp = date.fromisoformat(leg.expiry)
            if ctx.today >= exp and m >= p["exit_minute"]:
                ctx.close_leg(leg, "TIME_EXPIRY_1520")
                continue
            px = ctx.option(exp, leg.strike, leg.opt)
            if spot is None:
                spot = ctx.spot()
            d = option_delta(px, spot, leg.strike, tau_years(ctx.trading_sessions_until(exp), m), 1 if leg.opt == "CE" else -1)
            if d is not None and d >= p["stop_delta"]:
                ctx.log(f"[{self.name}] {leg.opt} {leg.strike} delta {d:.3f} >= {p['stop_delta']} (price {px}) - stop")
                ctx.close_leg(leg, "SL_DELTA")

        expiry = ctx.nearest_expiry()
        if expiry is None or ctx.trading_sessions_until(expiry) != 2:
            return

        # ---- DTE2 09:20 close: sell the 12-delta CE and PE ----
        if m == p["entry_minute"] and not st.get("entered"):
            st["entered"] = True              # one attempt per expiry, even if skipped below
            ctx.save()
            spot = ctx.spot()
            if spot is None:
                ctx.log(f"[{self.name}] no spot at 09:20 - skipping this expiry")
                return
            T = tau_years(2, m)
            step, w = config.STRIKE_STEP, p["strike_width"]
            atm = int(round(spot / step) * step)
            picks = {}
            for opt, cp in (("CE", 1), ("PE", -1)):
                strikes = list(range(atm, atm + w + step, step)) if opt == "CE" else list(range(atm - w, atm + step, step))
                best = None
                for k, px in sorted(ctx.chain(expiry, opt, strikes).items()):
                    if px < p["min_premium"] or (cp > 0 and k <= spot) or (cp < 0 and k >= spot) or not ctx.liquid(expiry, k, opt):
                        continue
                    d = option_delta(px, spot, k, T, cp)
                    if d is not None and (best is None or abs(d - p["target_delta"]) < abs(best[2] - p["target_delta"])):
                        best = (k, px, d)
                if best:
                    picks[opt] = best
            ctx.log(f"[{self.name}] spot {spot:.2f} expiry {expiry} picked "
                    + ", ".join(f"{o} {k} @ {px} (delta {d:.3f})" for o, (k, px, d) in picks.items()))
            if not picks:
                return
            if not ctx.can_enter(self.name, self.lots):
                ctx.log(f"[{self.name}] risk gate refused entry")
                return
            for opt, (k, px, d) in picks.items():
                ctx.open_leg(self.new_leg(expiry, k, opt, None, p["disaster_mult"], ref_price=px, entry_delta=round(d, 3)),
                             "ENTRY_DTE2_0920")
