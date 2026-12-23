"""
SENSEX expiry-day ATM straddle with re-entries and adjustments  (research: SENSEX_RESEARCH REGISTRY P105,
Arun's blog "Sensex expiry day ..."; code SENSEX_RESEARCH/code/p105_backtest.py, row A)

Expiry day only (nearest SENSEX weekly expires today). Decisions on 1-min closes, as the backtest:
  09:22 close   ATM = spot rounded to 100. SELL the ATM CE and ATM PE ("core" legs).
  core leg      target: close <= 0.5 x entry -> buy back, then SELL a fresh ATM leg on the SAME side (core again).
                stop:   close >= 1.6 x entry -> buy back, then SELL an "adjustment" leg on the OPPOSITE side
                        (after a CE stop sell a PE, after a PE stop sell a CE) at the strike priced nearest Rs100.
  adj leg       stop:   close >= 1.5 x entry -> buy back, then SELL another adjustment on ITS opposite side.
                no target.
  no new legs after 15:00 close (backtest assumption; the source gives no cut-off)
  15:15 close   exit whatever is still open.
Every exit is followed by at most one new leg, so at most 2 legs are open at once.
Backtest (P105 A, Aug 2023 - Dec 2026, lot 20): +Rs2.62L over 175 expiries, t 3.64, win 69%, max DD -Rs22.2k, ~8 legs/day.
"""
from __future__ import annotations

from datetime import date

import config
from strategies.base import Strategy


class ExpiryAdjust(Strategy):
    name = "expiry_adjust"

    def on_minute(self, ctx) -> None:
        p = self.p
        m = ctx.minute
        st = ctx.sstate(self.name)
        today = ctx.today.isoformat()
        if st.get("day") != today:
            st.clear()
            st["day"] = today

        # ---- manage open legs first (also covers restarts) -----------------
        for leg in list(ctx.open_legs(self.name)):
            exp = date.fromisoformat(leg.expiry)
            if m >= p["exit_minute"] or ctx.today > exp:
                ctx.close_leg(leg, "TIME_1515")
                continue
            px = ctx.option(exp, leg.strike, leg.opt)
            if px is None or leg.entry_price is None:
                continue
            kind = (leg.meta or {}).get("kind", "core")
            tgt = leg.entry_price * p["core_target_mult"] if kind == "core" else None
            if tgt is not None and px <= tgt:
                if ctx.close_leg(leg, "TARGET"):
                    self._follow(ctx, exp, "core", leg.opt, m, "REENTRY_ATM")
            elif leg.sl is not None and px >= leg.sl:
                if ctx.close_leg(leg, "SL"):
                    self._follow(ctx, exp, "adj", "PE" if leg.opt == "CE" else "CE", m, "ADJUST")

        expiry = ctx.nearest_expiry()
        if expiry is None or expiry != ctx.today:
            return

        # ---- 09:22 close: enter the ATM straddle ------------------------------
        if m == p["entry_minute"] and not st.get("entered"):
            st["entered"] = True          # one attempt per day, even if skipped below
            ctx.save()
            atm = self._atm(ctx)
            if atm is None:
                ctx.log(f"[{self.name}] no spot at entry - skipping today")
                return
            prices = {}
            for opt in ("CE", "PE"):
                px = ctx.option(expiry, atm, opt)
                if px is None or px <= 0 or not ctx.liquid(expiry, atm, opt):
                    ctx.log(f"[{self.name}] {opt} {atm} has no valid price/volume at entry - skipping today")
                    return
                prices[opt] = px
            if not ctx.can_enter(self.name, 2 * self.lots):      # margin_per_lot is per naked leg
                ctx.log(f"[{self.name}] risk gate refused entry")
                return
            ctx.log(f"[{self.name}] ATM {atm}  CE {prices['CE']}  PE {prices['PE']}")
            for opt in ("CE", "PE"):
                self._open(ctx, expiry, atm, opt, "core", prices[opt], "ENTRY_0922")

    # ---- helpers ----------------------------------------------------------------
    def _atm(self, ctx):
        spot = ctx.spot()
        if spot is None:
            return None
        step = config.STRIKE_STEP
        return int(round(spot / step) * step)

    def _follow(self, ctx, expiry, kind, opt, m, reason):
        """The new leg after a target (core, same side, ATM) or a stop (adjustment, opposite side, ~Rs100)."""
        p = self.p
        if m > p["last_new_minute"] or ctx.today != expiry:
            return
        if kind == "core":
            k = self._atm(ctx)
            px = None if k is None else ctx.option(expiry, k, opt)
            if k is None or px is None or px <= 0 or not ctx.liquid(expiry, k, opt):
                ctx.log(f"[{self.name}] {reason}: no valid ATM {opt} - no new leg")
                return
        else:
            pick = self._nearest_premium(ctx, expiry, opt)
            if pick is None:
                ctx.log(f"[{self.name}] {reason}: no {opt} near Rs{p['adj_premium']:.0f} - no new leg")
                return
            k, px = pick
        if not ctx.can_enter(self.name, self.lots):
            ctx.log(f"[{self.name}] {reason}: risk gate refused the new leg")
            return
        self._open(ctx, expiry, k, opt, kind, px, reason)

    def _nearest_premium(self, ctx, expiry, opt):
        p = self.p
        atm = self._atm(ctx)
        if atm is None:
            return None
        step, w = config.STRIKE_STEP, p["strike_width"]
        strikes = list(range(atm - w, atm + w + step, step))
        chain = ctx.chain(expiry, opt, strikes)
        cands = [(k, v) for k, v in sorted(chain.items()) if v > 0 and ctx.liquid(expiry, k, opt)]
        return min(cands, key=lambda kv: abs(kv[1] - p["adj_premium"]), default=None)

    def _open(self, ctx, expiry, k, opt, kind, ref, reason):
        p = self.p
        sl, dis = (p["core_sl_mult"], p["core_disaster_mult"]) if kind == "core" else (p["adj_sl_mult"], p["adj_disaster_mult"])
        ctx.open_leg(self.new_leg(expiry, k, opt, sl, dis, ref_price=ref, kind=kind), reason)
