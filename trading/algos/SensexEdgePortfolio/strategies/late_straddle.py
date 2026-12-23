"""
SENSEX expiry-day "late entry" ATM straddle  (research: SENSEX_RESEARCH REGISTRY P104, code p104_late_straddle.py;
source: Arun's blog "Sensex expiry day late entry")
Backtest Aug 2023 - Dec 2026, 1 lot (20), BSE costs + 1.5 pt/order: +Rs97.8k over 175 expiries, t 3.09, win 61%,
every year positive, MDD -Rs15.5k, worst day -Rs10.7k. With NEP + SEP: +Rs0.93L, worst fall unchanged (corr ~0).

Expiry day only (nearest SENSEX weekly expires today):
  12:00 close  ATM = strike nearest SENSEX spot (100-pt step). SELL the ATM CE and the ATM PE
               (skip the day if either has no valid price/volume).
  each 1-min close   close >= 1.8 x entry -> exit that leg; the OTHER leg's stop then moves to its entry price
                     (move-to-cost, as the source; the backtest showed it costs ~Rs6k over 3.4 years - kept as told).
  15:20 close  exit whatever is still open (intraday only, nothing carried overnight).
"""
from __future__ import annotations

from datetime import date

import config
from strategies.base import Strategy


class LateStraddle(Strategy):
    name = "late_straddle"

    def on_minute(self, ctx) -> None:
        p = self.p
        m = ctx.minute
        st = ctx.sstate(self.name)
        today = ctx.today.isoformat()
        if st.get("day") != today:
            st.clear()
            st["day"] = today

        # ---- manage open legs first (also covers restarts) ----
        stopped = False
        for leg in ctx.open_legs(self.name):
            if m >= p["exit_minute"]:
                ctx.close_leg(leg, "TIME_1520")
                continue
            px = ctx.option(date.fromisoformat(leg.expiry), leg.strike, leg.opt)
            if px is not None and leg.sl is not None and px >= leg.sl:
                ctx.close_leg(leg, "SL_COST" if leg.entry_price is not None and leg.sl <= leg.entry_price else "SL")
                stopped = True
        if stopped and p.get("move_to_cost"):
            for leg in ctx.open_legs(self.name):
                if leg.entry_price is not None and (leg.sl is None or leg.sl > leg.entry_price):
                    leg.sl = round(leg.entry_price, 2)
                    ctx.log(f"[{self.name}] other leg stopped - {leg.opt} {leg.strike} stop moved to cost {leg.sl}")
            ctx.save()

        expiry = ctx.nearest_expiry()
        if expiry is None or expiry != ctx.today:
            return

        # ---- 12:00 close: enter the ATM straddle ----
        if m == p["entry_minute"] and not st.get("entered"):
            st["entered"] = True              # one attempt per expiry, even if skipped below
            ctx.save()
            spot = ctx.spot()
            if spot is None:
                ctx.log(f"[{self.name}] no spot at 12:00 - skipping today")
                return
            atm = int(round(spot / config.STRIKE_STEP) * config.STRIKE_STEP)
            st["atm"] = atm
            prices = {}
            for opt in ("CE", "PE"):
                px = ctx.option(expiry, atm, opt)
                if px is None or px < p["min_premium"] or not ctx.liquid(expiry, atm, opt):
                    ctx.log(f"[{self.name}] {opt} {atm} has no valid price/volume at 12:00 - skipping today")
                    return
                prices[opt] = px
            if not ctx.can_enter(self.name, self.lots):
                ctx.log(f"[{self.name}] risk gate refused entry")
                return
            ctx.log(f"[{self.name}] spot {spot:.2f} -> ATM {atm}  CE {prices['CE']}  PE {prices['PE']}")
            for opt in ("CE", "PE"):
                ctx.open_leg(self.new_leg(expiry, atm, opt, p["sl_mult"], p["disaster_mult"], ref_price=prices[opt]),
                             "ENTRY_EXPIRY_1200")
