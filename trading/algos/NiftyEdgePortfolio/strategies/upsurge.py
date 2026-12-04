"""
Upsurge option-BUYING systems (backtest: NIFTY_DTE_EDGE_RESEARCH/code/p44_upsurge_option_buying.py, P44).
Both on 3-min bars aligned to 09:15, decided on each bar's close (minute 3j+2):

upsurge_ce  (NIFTY near-month FUTURES chart)
  entry  close > Supertrend(10,3) and RSI(14) > 75 and close > pivot R1 (prev-day futures H/L/C)
         and close > upper Bollinger(20, 3.5) and Williams %R(14) > -10
  exit   bar close < Supertrend | 15% stop on 1-min option closes, trailed 15/15 | 15:15
upsurge_pe  (NIFTY SPOT chart, bars closing 09:20 or later)
  entry  close < lower Bollinger(20, 3.0) and RSI(14) < 25 and close < pivot S1
         and ADX(14) < 30 and close < Supertrend(10,4)
  exit   bar close > Supertrend(10,4) | 20% stop on 1-min option closes | 15:15
Both BUY the nearest-expiry option (today's on expiry day) whose premium is nearest Rs250
among strikes within +/-1500 of spot. One position at a time, max 10 entries a day, no
entry on the bar where a position was open. Intraday only.
"""
from __future__ import annotations

import time
from datetime import date

import numpy as np

import indicators
from strategies.base import Strategy


class _UpsurgeBuy(Strategy):
    name = "upsurge"
    opt = "CE"
    chart = "spot"          # "fut" or "spot"

    def _day_setup(self, ctx):
        """Once per day: pivots from the previous session and the indicator state after the history."""
        p = self.p
        key = ctx.today.isoformat()
        if getattr(self, "_setup", (None,))[0] == key:
            return self._setup[1]
        last_fail = getattr(self, "_setup_fail", (None, -999))
        if last_fail[0] == key and ctx.minute - last_fail[1] < 15:     # failed warm-up: retry at most every 15 min
            return None
        if time.time() < getattr(ctx, "history_not_before", 0.0):   # start-up delay: no download yet, not a failure
            return None
        n = p["bar_minutes"]
        hist = ctx.fut_history_bars(n, p.get("history_days")) if self.chart == "fut" else ctx.spot_history_bars(n, p.get("history_days"))
        out = None
        missing = list(getattr(ctx, "history_missing", None) or [])
        if hist and missing:
            ctx.log(f"[{self.name}] indicator warm-up NOT READY: history missing for {', '.join(missing)} - retrying in 15 min")
        elif hist:
            prev_day = hist[-1][0]
            prev = [b for b in hist if b[0] == prev_day]
            r1, s1 = indicators.classic_pivots(max(b[3] for b in prev), min(b[4] for b in prev), prev[-1][5])
            try:
                run = indicators.Runner([b[3] for b in hist], [b[4] for b in hist], [b[5] for b in hist],
                                        st_mult=p["st_mult"], bb_k=p["bb_k"])
                out = (run, r1, s1)
            except ValueError as e:
                ctx.log(f"[{self.name}] indicator warm-up failed: {e}")
        if out is not None:                    # cache only a successful setup (a failed warm-up is retried)
            self._setup = (key, out)
        else:
            self._setup_fail = (key, ctx.minute)
        return out

    def _signal(self, ctx, st):
        """Evaluate the bar that has just closed. Returns True on an entry signal (and stores the trend in st)."""
        p = self.p
        setup = self._day_setup(ctx)
        today = ctx.fut_bars(p["bar_minutes"]) if self.chart == "fut" else ctx.spot_bars(p["bar_minutes"])
        if setup is None or not today:
            return False
        if today[-1][0] * p["bar_minutes"] + p["bar_minutes"] - 1 != ctx.minute:   # a gap in today's bars: no decision
            return False
        run, r1, s1 = setup
        ind = run.last([b[2] for b in today], [b[3] for b in today], [b[4] for b in today])
        c = today[-1][4]
        st["st_up"] = bool(ind["st_up"])
        if self.opt == "CE":
            return (c > r1 and ind["st_up"] and ind["rsi"] > p["rsi_level"] and c > ind["bbu"] and ind["wr"] > p["wr_level"])
        return (ctx.minute >= p["first_bar_close_minute"] and c < s1 and not ind["st_up"]
                and ind["rsi"] < p["rsi_level"] and c < ind["bbl"] and ind["adx"] < p["adx_max"])

    def _pick(self, ctx, expiry):
        p = self.p
        spot = ctx.spot()
        if spot is None:
            return None
        lo = int(np.ceil((spot - p["strike_range"]) / 50) * 50)
        strikes = list(range(lo, int(spot + p["strike_range"]) + 1, 50))
        best = None
        for k, px in ctx.chain(expiry, self.opt, strikes).items():
            if px <= 0 or not ctx.liquid(expiry, k, self.opt):
                continue
            if best is None or abs(px - p["target_premium"]) < abs(best[1] - p["target_premium"]):
                best = (k, px)
        return best

    def on_minute(self, ctx) -> None:
        p = self.p
        m = ctx.minute
        st = ctx.sstate(self.name)
        today = ctx.today.isoformat()
        if st.get("day") != today:
            st.clear()
            st.update(day=today, entries=0, open_at_bar=False)

        legs = ctx.open_legs(self.name)
        # ---- 1-min management of the open long: stop (+ trail), then end of day ----
        # The stop lives in the strategy state (st["stops"][leg.id] = [stop, next_trail_level]) because
        # the trailing stop moves after entry and the state dict is what is saved between minutes/restarts.
        stops = st.setdefault("stops", {})
        for leg in legs:
            if m >= p["exit_minute"]:
                ctx.close_leg(leg, "TIME_1515")
                continue
            px = ctx.option(date.fromisoformat(leg.expiry), leg.strike, leg.opt)
            sl, nxt = stops.get(leg.id, [leg.sl, None])
            if px is None or sl is None:
                continue
            if px <= sl:
                ctx.close_leg(leg, "SL")
                continue
            if p.get("trail_step") and nxt is not None and px >= nxt:
                while px >= nxt:
                    sl = round(sl + p["trail_step"] * leg.entry_price, 2)
                    nxt += p["trail_step"] * leg.entry_price
                stops[leg.id] = [sl, nxt]
                ctx.log(f"[{self.name}] trail {leg.opt} {leg.strike} -> stop {sl}")
                ctx.save()

        n = p["bar_minutes"]
        if m % n != n - 1 or m >= p["exit_minute"]:
            return
        # ---- bar close ----
        was_open = st.get("open_at_bar", False)
        sig = self._signal(ctx, st)
        legs = ctx.open_legs(self.name)
        for leg in legs:
            against = (not st.get("st_up", True)) if self.opt == "CE" else st.get("st_up", False)
            if against:
                ctx.close_leg(leg, "ST_EXIT")
        if was_open or ctx.open_legs(self.name):
            st["open_at_bar"] = bool(ctx.open_legs(self.name))
            ctx.save()
            return
        st["open_at_bar"] = False
        if not sig or st.get("entries", 0) >= p["max_entries"]:
            return
        expiry = ctx.nearest_expiry()
        if expiry is None:
            return
        pick = self._pick(ctx, expiry)
        if pick is None:
            ctx.log(f"[{self.name}] signal at bar close but no liquid {self.opt} near Rs{p['target_premium']}")
            return
        if not ctx.can_enter(self.name, self.lots):
            return
        st["entries"] = st.get("entries", 0) + 1
        leg = self.new_leg(expiry, pick[0], self.opt, p["sl_mult"], p.get("disaster_mult"), ref_price=pick[1])
        leg.side = "BUY"
        leg = ctx.open_leg(leg, f"ENTRY_{self.opt}_BREAKOUT")
        if leg is not None:
            st.setdefault("stops", {})[leg.id] = [leg.sl, leg.entry_price * (1 + p["trail_step"]) if p.get("trail_step") else None]
            st["open_at_bar"] = True
        ctx.save()


class UpsurgeCE(_UpsurgeBuy):
    name = "upsurge_ce"
    opt = "CE"
    chart = "fut"


class UpsurgePE(_UpsurgeBuy):
    name = "upsurge_pe"
    opt = "PE"
    chart = "spot"
