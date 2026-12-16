"""
NiftyPositionTrade core - pure strategy logic (no broker, no clock). Used by the live loop and by the replay,
so the two cannot drift apart. Research: NIFTY_DTE_EDGE_RESEARCH REGISTRY P83 ("Next Level Leap").

Once a day near the close (decision on that day's close / last price):
  * Direction: weekly Supertrend(10, 3) on COMPLETED weekly candles (a week completes on its last trading day,
    so the colour can only change on that day). Green -> call condor, red -> put condor.
  * Daily Supertrend(10, 3) is used only to time re-entries.
  * Condor (1 lot): nearest quarterly expiry (monthly expiry of Mar/Jun/Sep/Dec) at least MIN_DTE days away;
    K = spot rounded to the nearest WIDTH. Call: +K CE, -K+W CE, -K+2W CE, +K+3W CE. Put: +K PE, -K-W, -K-2W, +K-3W.
    Debit D = buys - sells; max profit W - D; target = TARGET_FRAC x (W - D).
  * Exits: target; weekly colour against the trade (and the opposite condor opens the same day); the last trading
    day before a Budget month; expiry day.
  * Entries (one condor at a time): weekly colour change; after a Budget month or an expiry, the first day weekly and
    daily agree; after a target, the daily turns against the weekly and then back. No entries in or on the last
    day before a Budget month. A trigger stays armed until all four legs are priced (or the colour changes).
"""
from __future__ import annotations

import math
from datetime import date, timedelta

CALL, PUT = 1, -1


# ---------------------------------------------------------------- indicators
def supertrend_dirs(h, l, c, n=10, mult=3.0) -> list[int]:
    """+1 green / -1 red per bar. Wilder ATR (ewm alpha 1/n, seeded with the first TR), standard band carry rules."""
    out, atr = [], None
    fu = fl = None
    d = 1
    for i in range(len(c)):
        pc = c[i - 1] if i else c[0]
        tr = max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc))
        atr = tr if atr is None else atr + (tr - atr) / n
        mid = (h[i] + l[i]) / 2
        ub, lb = mid + mult * atr, mid - mult * atr
        if i == 0:
            fu, fl = ub, lb
        else:
            fu = ub if (ub < fu or c[i - 1] > fu) else fu
            fl = lb if (lb > fl or c[i - 1] < fl) else fl
            if d == 1 and c[i] < fl:
                d = -1
            elif d == -1 and c[i] > fu:
                d = 1
        out.append(d)
    return out


def week_key(d: date):
    """Weeks end on Friday (pandas 'W-FRI'): a Saturday/Sunday special session (e.g. Budget Sunday 1 Feb 2026,
    Muhurat Sunday) belongs to the week of the FOLLOWING Friday - this reproduces the source report's weekly flips."""
    return (d + timedelta(days=(4 - d.weekday()) % 7)).isoformat()


def colours(bars, today_is_week_end: bool):
    """bars: [(date, o, h, l, c)] ascending, last = today (close = decision price).
    Returns (weekly_today, weekly_yesterday, daily_today, daily_yesterday)."""
    h = [b[2] for b in bars]; l = [b[3] for b in bars]; c = [b[4] for b in bars]
    dd = supertrend_dirs(h, l, c)
    weeks, keys = [], []
    for b in bars:
        k = week_key(b[0])
        if keys and keys[-1] == k:
            w = weeks[-1]; weeks[-1] = (w[0], max(w[1], b[2]), min(w[2], b[3]), b[4])
        else:
            keys.append(k); weeks.append((b[1], b[2], b[3], b[4]))
    wd = supertrend_dirs([w[1] for w in weeks], [w[2] for w in weeks], [w[3] for w in weeks])
    # colour as of today: this week's if today completes it, else last completed week's
    w_today = wd[-1] if today_is_week_end else (wd[-2] if len(wd) > 1 else None)
    # as of the previous trading day: that day never completes the current week (same week) unless the week changed
    same_week = len(bars) > 1 and week_key(bars[-2][0]) == keys[-1]
    if same_week:
        w_yday = wd[-2] if len(wd) > 1 else None
    else:   # yesterday was the last day of the previous week -> its completed colour
        w_yday = wd[-2] if len(wd) > 1 else None
    return w_today, w_yday, dd[-1], (dd[-2] if len(dd) > 1 else None)


# ---------------------------------------------------------------- condor helpers
def round_k(spot: float, width: int) -> int:
    return int(math.floor(spot / width + 0.5)) * width


def condor_legs(direction: int, k: int, width: int):
    """[(strike, 'CE'|'PE', +1 buy / -1 sell)]"""
    opt = "CE" if direction == CALL else "PE"
    s = width if direction == CALL else -width
    return [(k, opt, 1), (k + s, opt, -1), (k + 2 * s, opt, -1), (k + 3 * s, opt, 1)]


def quarterly_expiry(expiries, today: date, min_dte: int):
    """Nearest monthly expiry of Mar/Jun/Sep/Dec at least min_dte calendar days away (expiries = all listed dates)."""
    last_in_month = {}
    for e in sorted(expiries):
        last_in_month[(e.year, e.month)] = e
    for (y, m), e in sorted(last_in_month.items()):
        if m in (3, 6, 9, 12) and (e - today).days >= min_dte:
            return e
    return None


def is_budget_month(d: date, extra=()) -> bool:
    return d.month == 2 or (d.year, d.month) in set(tuple(x) for x in extra)


# ---------------------------------------------------------------- core
class PositionCore:
    def __init__(self, width=1000, min_dte=45, target_frac=0.5, budget_extra=((2019, 7), (2024, 7))):
        self.width, self.min_dte, self.target_frac, self.budget_extra = width, min_dte, target_frac, budget_extra
        self.pos = None          # dict(dir, expiry, k, legs=[[strike,opt,side,entry_px]], debit, target, entry_date, why)
        self.arm = None          # armed entry direction waiting for all four prices
        self.arm_why = None
        self.wait = "away"       # after a target: 'away' (daily must turn against weekly) -> 'back'; None = not waiting
        self.post_event = False  # after a Budget month / an expiry: enter on the first day weekly == daily
        self.last_day = None
        self.last_w = None       # weekly colour at the last decision (so a missed Friday still counts as a flip)

    # -- persistence
    def to_dict(self):
        return dict(pos=self.pos, arm=self.arm, arm_why=self.arm_why, wait=self.wait, post_event=self.post_event,
                    last_day=self.last_day, last_w=self.last_w)

    def load(self, st: dict):
        for k in ("pos", "arm", "arm_why", "wait", "post_event", "last_day", "last_w"):
            if k in st:
                setattr(self, k, st[k])

    # -- valuation
    @staticmethod
    def value(legs, px):
        """Condor value in points (buys minus sells) from px[(strike,opt)]; None if a price is missing."""
        tot = 0.0
        for strike, opt, side, *_ in legs:
            p = px.get((int(strike), opt))
            if p is None or p != p:
                return None
            tot += side * p
        return tot

    def step(self, today: date, bars, spot: float, prices, expiries, next_trading_day: date):
        """One daily decision. prices(expiry, [(strike,opt)]) -> {(strike,opt): ltp}. Returns a list of events."""
        ev = []
        if self.last_day == today.isoformat():
            return ev
        week_end = next_trading_day is None or week_key(next_trading_day) != week_key(today)
        W, Wy, D, Dy = colours(bars, week_end)
        if W is None or D is None:
            return [dict(type="INFO", msg="not enough history")]
        budget_now = is_budget_month(today, self.budget_extra)
        before_budget = (not budget_now and next_trading_day is not None
                         and is_budget_month(next_trading_day, self.budget_extra))
        prev_w = self.last_w if self.last_w is not None else Wy
        flip = prev_w is not None and W != prev_w

        # ---------------- exits ----------------
        exited_today = False
        if self.pos is not None:
            p = self.pos
            px = prices(p["expiry"], [(s, o) for s, o, *_ in p["legs"]])
            val = self.value(p["legs"], px)
            exp = date.fromisoformat(p["expiry"])
            why = None
            if today > exp:
                val = sum(sd * max(0.0, (spot - s) if o == "CE" else (s - spot)) for s, o, sd, *_ in p["legs"])
                px = {(int(s), o): max(0.0, (spot - s) if o == "CE" else (s - spot)) for s, o, *_ in p["legs"]}
                why = "Expired while stopped (settled at intrinsic from today's spot)"
            elif val is None:
                ev.append(dict(type="MISSING", msg="no price for a leg - position held, check tomorrow"))
            elif today == exp:
                why = "Expiry day"
            elif val - p["debit"] >= p["target"]:
                why = "Target reached"
            elif W != p["dir"]:
                why = "Weekly turned against"
            elif before_budget:
                why = "Before Budget month"
            if why:
                ev.append(dict(type="EXIT", why=why, value=val, pos=p, prices=px, spot=spot))
                self.pos = None
                if why == "Target reached":
                    self.wait = "away"; self.post_event = False
                elif why.startswith("Expire") or why in ("Expiry day", "Before Budget month"):
                    self.post_event = True; self.wait = None
                    exited_today = True
                else:
                    self.wait = None

        # ---------------- triggers ----------------
        if budget_now or before_budget:
            self.post_event = True; self.wait = None
            if flip:
                self.arm, self.arm_why = W, "Weekly colour change (in Budget block)"
        elif flip:
            self.arm, self.arm_why = W, "Weekly turned " + ("green" if W == CALL else "red")
            self.wait = None; self.post_event = False
        elif self.pos is None and self.post_event and W == D and not exited_today:
            self.arm, self.arm_why = W, "After Budget month / expiry, weekly and daily agree"
            self.post_event = False
        elif self.pos is None and self.wait == "away" and D != W:
            self.wait = "back"
        elif self.pos is None and self.wait == "back" and D == W:
            self.arm, self.arm_why = W, "Daily turned back to the weekly colour"
            self.wait = None
        if self.arm is not None and self.arm != W:
            self.arm = None; self.arm_why = None

        # ---------------- entry ----------------
        if self.pos is None and self.arm is not None and not budget_now and not before_budget:
            e = quarterly_expiry(expiries, today, self.min_dte)
            if e is None:
                ev.append(dict(type="MISSING", msg="no quarterly expiry listed"))
            else:
                k = round_k(spot, self.width)
                legs = condor_legs(self.arm, k, self.width)
                px = prices(e.isoformat(), [(s, o) for s, o, _ in legs])
                val = self.value(legs, px)
                if val is None or any((px.get((s, o)) or 0) <= 0 for s, o, _ in legs):
                    ev.append(dict(type="WAIT_PRICES", dir=self.arm, expiry=e.isoformat(), k=k))
                elif not (0 < val < self.width):
                    ev.append(dict(type="SKIP", msg=f"debit {val:.1f} outside 0..{self.width}"))
                    self.arm = None
                else:
                    self.pos = dict(dir=self.arm, expiry=e.isoformat(), k=k,
                                    legs=[[s, o, sd, px[(s, o)]] for s, o, sd in legs],
                                    debit=round(val, 2), target=round(self.target_frac * (self.width - val), 2),
                                    entry_date=today.isoformat(), why=self.arm_why, entry_spot=spot)
                    ev.append(dict(type="ENTRY", pos=self.pos))
                    self.arm = None; self.arm_why = None; self.wait = None; self.post_event = False
        self.last_day = today.isoformat(); self.last_w = W
        return ev
