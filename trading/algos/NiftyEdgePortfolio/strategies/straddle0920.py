"""
09:20 expiry-day ATM straddle  (NIFTY_0DTE_STRADDLE_0920_SL30)
Backtest: Obsidian/NIFTY/PODCAST_STRADDLE_STRANGLE_TEST (engine.run_A, entry 09:20, sl 0.30, dtes (0,), struct atm)
2021-01 -> 2026-12, 1 lot: Rs2.06L over 307 expiries, 68% win, max DD -Rs12.7k, positive every year.

Expiry day only (nearest weekly expires today):
  09:20 close  ATM = strike nearest NIFTY spot (50-pt step). SELL the ATM CE and the ATM PE
               (skip the day if either has no valid price/volume).
  each 1-min close   if close >= 1.3 x entry premium -> exit that leg (legs independent, no trailing).
  15:15 close  exit whatever is still open.
"""
from __future__ import annotations

from strategies.base import Strategy


class Straddle0920(Strategy):
    name = "straddle0920"

    def on_minute(self, ctx) -> None:
        p = self.p
        m = ctx.minute
        st = ctx.sstate(self.name)
        today = ctx.today.isoformat()
        if st.get("day") != today:
            st.clear()
            st["day"] = today

        # ---- manage open legs first (also covers restarts) -----------------
        for leg in ctx.open_legs(self.name):
            px = ctx.option(_d(leg.expiry), leg.strike, leg.opt)
            if m >= p["exit_minute"]:
                ctx.close_leg(leg, "TIME_1515")
            elif px is not None and leg.sl is not None and px >= leg.sl:
                ctx.close_leg(leg, "SL")

        expiry = ctx.nearest_expiry()
        if expiry is None or expiry != ctx.today:
            return

        # ---- 09:20 close: enter the ATM straddle --------------------------------
        if m == p["entry_minute"] and not st.get("entered"):
            st["entered"] = True          # one attempt per day, even if skipped below
            ctx.save()
            spot = ctx.spot()
            if spot is None:
                ctx.log(f"[{self.name}] no spot at entry - skipping today")
                return
            step = p["strike_step"]
            atm = int(round(spot / step) * step)
            st["atm"] = atm
            prices = {}
            for opt in ("CE", "PE"):
                px = ctx.option(expiry, atm, opt)
                if px is None or px < p["min_premium"] or not ctx.liquid(expiry, atm, opt):
                    ctx.log(f"[{self.name}] {opt} {atm} has no valid price/volume at entry - skipping today")
                    return
                prices[opt] = px
            if not ctx.can_enter(self.name, self.lots):
                ctx.log(f"[{self.name}] risk gate refused entry")
                return
            ctx.log(f"[{self.name}] spot {spot:.2f} -> ATM {atm}  CE {prices['CE']}  PE {prices['PE']}")
            for opt in ("CE", "PE"):
                leg = self.new_leg(expiry, atm, opt, p["sl_mult"], p["disaster_mult"], ref_price=prices[opt])
                ctx.open_leg(leg, "ENTRY_0920")


def _d(s):
    from datetime import date
    return date.fromisoformat(s)
