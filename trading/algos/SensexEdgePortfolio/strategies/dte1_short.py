"""
SENSEX day-before-expiry short strangle / straddle  (research: SENSEX_RESEARCH REGISTRY P60 / P61,
code p60_strangle_premium_grid.py, configs E1_1315_100_SL1.5 and E1_1315_ATM_SL2.0)

DTE1 (the trading session before the nearest SENSEX weekly expiry):
  13:14 close  ATM = spot rounded to 100
  13:15 close  strangle100: CE >= ATM and PE <= ATM (within strike_width) with the premium nearest Rs100,
               among strikes that traded in the last minutes; skip the day if a leg is > 30% off target
               straddle:    ATM CE + ATM PE
               SELL both legs (both required)
  every 1-min close, overnight included   close >= sl_mult x entry -> exit that leg
  expiry day 15:15 close   exit whatever is still open
"""
from __future__ import annotations

from datetime import date

import config
from strategies.base import Strategy


class Dte1Short(Strategy):
    name = "dte1_short"

    def on_minute(self, ctx) -> None:
        p = self.p
        m = ctx.minute
        st = ctx.sstate(self.name)
        today = ctx.today.isoformat()
        if st.get("day") != today:
            st.clear()
            st["day"] = today

        # ---- manage open legs (DTE1 13:15 -> expiry 15:15) ----
        for leg in ctx.open_legs(self.name):
            exp = date.fromisoformat(leg.expiry)
            if ctx.today >= exp and m >= p["exit_minute"]:
                ctx.close_leg(leg, "TIME_EXPIRY_1515")
                continue
            px = ctx.option(exp, leg.strike, leg.opt)
            if px is not None and leg.sl is not None and px >= leg.sl:
                ctx.close_leg(leg, "SL")

        expiry = ctx.nearest_expiry()
        if expiry is None or ctx.trading_sessions_until(expiry) != 1:
            return

        if m == p["select_minute"] and "atm" not in st:
            spot = ctx.spot()
            step = config.STRIKE_STEP
            st["atm"] = None if spot is None else int(round(spot / step) * step)
            ctx.save()

        if m == p["entry_minute"] and st.get("atm") and not st.get("entered"):
            st["entered"] = True              # one attempt per expiry, even if skipped below
            ctx.save()
            pick = self._pick(ctx, expiry, st["atm"])
            ctx.log(f"[{self.name}] ATM {st['atm']} expiry {expiry} picked {pick}")
            if not pick or (p["need_both_legs"] and len(pick) < 2):
                ctx.log(f"[{self.name}] no valid pair at 13:15 - skipping this expiry")
                return
            if not ctx.can_enter(self.name, self.lots):
                ctx.log(f"[{self.name}] risk gate refused entry")
                return
            for opt, (k, px) in pick.items():
                ctx.open_leg(self.new_leg(expiry, k, opt, p["sl_mult"], p["disaster_mult"], ref_price=px), "ENTRY_DTE1_1315")

    def _pick(self, ctx, expiry, atm):
        p = self.p
        step = config.STRIKE_STEP
        out = {}
        for opt in ("CE", "PE"):
            if p["target_premium"] is None:                    # straddle: ATM only
                px = ctx.option(expiry, atm, opt)
                if px is None or px <= 0 or not ctx.liquid(expiry, atm, opt):
                    return None
                out[opt] = (atm, px)
                continue
            w = p["strike_width"]
            strikes = list(range(atm, atm + w + step, step)) if opt == "CE" else list(range(atm - w, atm + step, step))
            chain = ctx.chain(expiry, opt, strikes)
            cands = [(k, v) for k, v in sorted(chain.items()) if v > 0 and ctx.liquid(expiry, k, opt)]
            best = min(cands, key=lambda kv: abs(kv[1] - p["target_premium"]), default=None)   # ascending, first minimum wins
            if best is None or abs(best[1] - p["target_premium"]) > p["max_premium_diff_pct"] * p["target_premium"]:
                return None
            out[opt] = best
        return out


class Strangle100Dte1(Dte1Short):
    name = "strangle100_dte1"


class StraddleDte1(Dte1Short):
    name = "straddle_dte1"
