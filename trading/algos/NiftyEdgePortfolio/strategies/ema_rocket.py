"""
EMA Rocket  (backtest: NIFTY_DTE_EDGE_RESEARCH P118 rules + P122 roll; code/p118_ema_rocket.py with P_ROLL=10)

Vaibhav's "EMA Rocket" (Sahi "Inside the Trade" podcast), calls only.
  15-min NIFTY spot bars aligned to 09:15 (last bar 15:15-15:29), EMA10 and EMA25 of bar closes,
  computed continuously across days (alpha = 2 / (n + 1), seeded from the first close).
  EMA10 closes above EMA25 (was <= at the previous close), flat
      -> BUY the monthly CE whose price is nearest Rs100 at once (= the next bar's open);
         a cross on the last bar (15:15-15:29) is acted on at the next session's first candle.
  EMA10 closes below EMA25 while holding -> SELL at once (same timing).
  No stop-loss, no target. Held overnight.
  Roll: at the first candle of a session with <= roll_days calendar days left to the held expiry,
      sell it and buy the ~Rs100 CE of the first monthly with more than roll_days left.
  Monthly = the last listed expiry of its calendar month. If that expiry has no prices, the nearest
  expiry with more than roll_days left is used (the backtest's data-gap fallback).
  A fresh start does not enter mid-trend: it waits for the next bullish cross.
"""
from __future__ import annotations

from datetime import date

from strategies.base import Strategy


def ema_step(prev: float | None, close: float, n: int) -> float:
    return close if prev is None else prev + 2.0 / (n + 1) * (close - prev)


def monthly_expiries(expiries: list[date]) -> list[date]:
    last = {}
    for e in expiries:
        k = (e.year, e.month)
        if k not in last or e > last[k]:
            last[k] = e
    return sorted(last.values())


class EmaRocket(Strategy):
    name = "ema_rocket"

    # ---- indicator ------------------------------------------------------------
    def _warm(self, ctx, st):
        p = self.p
        ef = es = None
        diff = None
        for row in ctx.spot_history_bars(p["bar_minutes"], p["history_days"]):
            ef, es = ema_step(ef, row[5], p["fast"]), ema_step(es, row[5], p["slow"])
            diff = ef - es
        st["ef"], st["es"], st["diff"] = ef, es, diff
        return diff

    def on_minute(self, ctx) -> None:
        p = self.p
        m = ctx.minute
        n = p["bar_minutes"]
        st = ctx.sstate(self.name)
        today = ctx.today.isoformat()
        last_j = 374 // n

        if "ef" not in st:
            d = self._warm(ctx, st)
            st.update(bar_day=None, last_bar=None, pending=None)
            ctx.log(f"[{self.name}] indicator warmed: EMA{p['fast']}-EMA{p['slow']} = {d if d is None else round(d, 2)}"
                    " (waits for the next bullish cross)")
            ctx.save()

        # ---- new session: re-warm if any bar of the previous session was missed ----
        if st.get("bar_day") != today:
            prev = ctx.previous_session()
            complete = st.get("bar_day") is None or (prev is not None and st.get("bar_day") == prev.isoformat()
                                                     and st.get("last_bar") == last_j)
            if not complete:
                d = self._warm(ctx, st)
                ctx.log(f"[{self.name}] indicator re-warmed (last processed {st.get('bar_day')} bar {st.get('last_bar')}); "
                        f"EMA diff {d if d is None else round(d, 2)}")
                if ctx.open_legs(self.name) and d is not None and d < 0:
                    st["pending"] = {"act": "SELL", "day": "NEXT"}      # trend ended while we were away
            st["bar_day"], st["last_bar"] = today, None
            ctx.save()

        # ---- 1) action decided on the previous session's last bar -------------
        pend = st.get("pending")
        if pend and pend.get("day") == "NEXT" and pend.get("from") != today:
            st["pending"] = None
            self._act(ctx, pend["act"], "NEXT_OPEN")
            ctx.save()

        # ---- 2) roll at the first candle of the session ------------------------
        # The replacement is found BEFORE the held call is sold. No replacement -> keep holding and retry every
        # roll_retry_minutes; on the held contract's expiry day it is closed at expiry_exit_minute if still unrolled.
        if m >= p["roll_minute"] and st.get("roll_done") != today and (m - st.get("roll_try", -999) >= p["roll_retry_minutes"]
                                                                        or st.get("roll_try_day") != today):
            st["roll_try"], st["roll_try_day"] = m, today
            due = [l for l in ctx.open_legs(self.name) if (date.fromisoformat(l.expiry) - ctx.today).days <= p["roll_days"]]
            if not due:
                st["roll_done"] = today
            for leg in due:
                pick = self._pick(ctx)
                if pick is None:
                    ctx.log(f"[{self.name}] roll due on {leg.strike}CE {leg.expiry} but no replacement priced - holding, retry later")
                    if leg.expiry == today and m >= p["expiry_exit_minute"]:
                        ctx.close_leg(leg, "EXPIRY_NO_ROLL")
                        st["roll_done"] = today
                    continue
                if ctx.close_leg(leg, f"ROLL_DTE{p['roll_days']}"):
                    self._open(ctx, "ROLL", pick)
                st["roll_done"] = today
            ctx.save()

        # ---- 3) completed bars: update the EMAs, act on crosses ----------------
        last = st.get("last_bar")
        if (m + 1) % n == 0 or m == 374 or last is None or last < (m + 1) // n - 1:
            for b in ctx.spot_bars(n):
                j = b[0]
                if last is not None and j <= last:
                    continue
                ef, es = ema_step(st["ef"], b[4], p["fast"]), ema_step(st["es"], b[4], p["slow"])
                d, prev = ef - es, st.get("diff")
                st.update(ef=ef, es=es, diff=d, last_bar=j)
                last = j
                act = None
                if prev is not None and d > 0 >= prev:
                    act = "BUY"
                elif prev is not None and d < 0 <= prev:
                    act = "SELL"
                if act:
                    ctx.log(f"[{self.name}] bar {j} close {b[4]}: EMA{p['fast']} {ef:.2f} vs EMA{p['slow']} {es:.2f} -> {act}")
                    if j >= last_j:
                        st["pending"] = {"act": act, "day": "NEXT", "from": today}
                    else:
                        st["pending"] = None
                        self._act(ctx, act, "CROSS")
                ctx.save()

    # ---- orders ------------------------------------------------------------------
    def _act(self, ctx, act, why):
        held = ctx.open_legs(self.name)
        if act == "SELL":
            for leg in held:
                ctx.close_leg(leg, f"CROSS_DOWN_{why}" if why != "CROSS" else "CROSS_DOWN")
        elif act == "BUY" and not held:
            self._open(ctx, f"ENTRY_{why}")

    def _pick(self, ctx):
        p = self.p
        spot = ctx.spot()
        if spot is None:
            return None
        step = 50
        atm = int(round(spot / step) * step)
        strikes = list(range(atm - 500, atm + p["strike_range"] + step, step))
        far = [e for e in ctx.expiries() if (e - ctx.today).days > p["roll_days"]]
        monthly = [e for e in monthly_expiries(ctx.expiries()) if e in far]
        order = monthly[:1] + [e for e in far if e not in monthly[:1]]
        for e in order:
            best = None
            for k, px in ctx.chain(e, "CE", strikes).items():
                if px is None or px <= 0 or not ctx.liquid(e, k, "CE"):
                    continue
                key = (abs(px - p["target_premium"]), px)
                if best is None or key < best[0]:
                    best = (key, k, px)
            if best:
                return e, best[1], best[2], (e in monthly[:1])
        return None

    def _open(self, ctx, reason, pick=None):
        pick = pick or self._pick(ctx)
        if pick is None:
            ctx.log(f"[{self.name}] {reason}: no ~Rs{self.p['target_premium']:.0f} call found - skipped")
            return None
        e, k, px, is_monthly = pick
        if not is_monthly:
            ctx.log(f"[{self.name}] {reason}: monthly has no prices - using {e} (fallback)")
        if not ctx.can_enter(self.name, self.lots):
            ctx.log(f"[{self.name}] {reason}: risk gate refused entry")
            return None
        leg = self.new_leg(e, k, "CE", None, self.p.get("disaster_mult"), ref_price=px)
        leg.side = "BUY"
        return ctx.open_leg(leg, reason)
