"""
Overnight (BTST) option BUYING - Sanket's rules (Sahi "Inside the Trade" podcast).
NIFTY (nifty_btst_option_buy): research NIFTY_DTE_EDGE_RESEARCH REGISTRY P63 (Rs62.5 premium, band Rs50-75).
SENSEX (SEP btst150, a subclass of this class): P64 (Rs150, band Rs120-180).

Every trading day, expiry = nearest weekly (the NEXT one on expiry day):
  09:20 close   for CE and for PE separately: the strike whose premium is nearest the target,
                armed only if that premium is within [min_premium, max_premium]
  09:21-15:25   1-min close >= 1.5 x the 09:20 premium -> BUY that option (once per side per day;
                CE and PE can both be held)
  every 1-min close, overnight included   close <= 0.5 x entry -> exit (stop)
  next session 09:24 close (= 09:25 open)  exit whatever is still open (no target)

Live vs backtest: the backtests triggered and stopped on the first 1-minute high/low touch and
filled at the level; this engine decides on 1-minute closes (as every NEP/SEP plug-in), so
entries come slightly later/higher and stops slightly later. Last entry 15:25 (backtest 15:29)
so the market order fills before the close. Measure the difference with the replay tool.
"""
from __future__ import annotations

from datetime import date

import config
from strategies.base import Strategy


class BtstOptionBuy(Strategy):
    name = "btst_option_buy"

    def on_minute(self, ctx) -> None:
        p = self.p
        m = ctx.minute
        st = ctx.sstate(self.name)
        today = ctx.today.isoformat()
        if st.get("day") != today:
            st.clear()
            st.update(day=today, armed={})

        # ---- open longs: next-session 09:25 exit, else 50% stop on 1-min closes ----
        for leg in ctx.open_legs(self.name):
            if leg.meta.get("entry_day", today) < today and m >= p["exit_minute"]:
                ctx.close_leg(leg, "NEXT_DAY_0925")
                continue
            px = ctx.option(date.fromisoformat(leg.expiry), leg.strike, leg.opt)
            if px is not None and leg.sl is not None and px <= leg.sl:
                ctx.close_leg(leg, "SL")

        # ---- 09:20: arm the CE and PE nearest the target premium (NIFTY Rs62.5, SENSEX Rs150) ----
        if m == p["select_minute"] and not st.get("selected"):
            st["selected"] = True
            expiry = ctx.entry_expiry()
            spot = ctx.spot()
            if expiry is None or spot is None:
                ctx.log(f"[{self.name}] no expiry/spot at 09:20 - no trade today")
                ctx.save()
                return
            for opt in ("CE", "PE"):
                pick = self._pick(ctx, expiry, spot, opt)
                if pick is None:
                    ctx.log(f"[{self.name}] {opt}: no liquid premium within Rs{p['min_premium']:.0f}-{p['max_premium']:.0f} at 09:20")
                    continue
                k, p0 = pick
                st["armed"][opt] = dict(expiry=expiry.isoformat(), strike=k, p0=p0, trigger=round(p0 * p["trigger_mult"], 2), done=False)
                ctx.log(f"[{self.name}] armed {opt} {k} exp {expiry} 09:20 premium {p0} -> buy at {st['armed'][opt]['trigger']}")
            ctx.save()

        # ---- 09:21-15:25: buy on a 1-min close at or above +50% ----
        if p["select_minute"] < m <= p["last_entry_minute"]:
            for opt, a in st.get("armed", {}).items():
                if a["done"]:
                    continue
                exp = date.fromisoformat(a["expiry"])
                px = ctx.option(exp, a["strike"], opt)
                if px is None or px < a["trigger"]:
                    continue
                a["done"] = True                       # one attempt per side per day, filled or not
                ctx.save()
                if not ctx.can_enter(self.name, self.lots):
                    ctx.log(f"[{self.name}] {opt} trigger hit but risk gate refused entry")
                    continue
                leg = self.new_leg(exp, a["strike"], opt, p["sl_mult"], p["disaster_mult"], ref_price=px, p0920=a["p0"], entry_day=today)
                leg.side = "BUY"
                ctx.open_leg(leg, f"ENTRY_{opt}_PLUS50")
                ctx.save()

    def _pick(self, ctx, expiry, spot, opt):
        p = self.p
        step = config.STRIKE_STEP
        atm = int(round(spot / step) * step)
        w, itm = p["strike_width"], p["itm_width"]
        strikes = list(range(atm - itm, atm + w + step, step)) if opt == "CE" else list(range(atm - w, atm + itm + step, step))
        cands = [(k, v) for k, v in sorted(ctx.chain(expiry, opt, strikes).items()) if v > 0 and ctx.liquid(expiry, k, opt)]
        best = min(cands, key=lambda kv: abs(kv[1] - p["target_premium"]), default=None)
        if best is None or not (p["min_premium"] <= best[1] <= p["max_premium"]):
            return None
        return best


class NiftyBtstOptionBuy(BtstOptionBuy):
    name = "nifty_btst_option_buy"
