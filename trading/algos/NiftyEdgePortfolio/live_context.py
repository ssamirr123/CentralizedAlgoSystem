"""
Live implementation of context.Context: Angel One prices + orders (or paper fills in DRY_RUN).
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta

import config
import feed
import instruments
from broker import orders
from context import Context, Leg, minute_index
from risk import guard
from state import journal, store
from strategies.base import Strategy


def _exit_side(leg) -> str:
    """Order side that closes the leg (shorts are bought back, longs are sold)."""
    return "SELL" if leg.side == "BUY" else "BUY"


def _market_open_now() -> bool:
    now = datetime.now()
    return (9, 15) <= (now.hour, now.minute) and (now.hour, now.minute, now.second) <= (15, 29, 50)


class LiveContext(Context):
    def __init__(self, st: dict):
        self.st = st
        self.today = date.today()
        self.minute = -1
        self.block_new = False
        self.history_not_before = 0.0  # epoch seconds; indicator history is not downloaded before this
        self.day_pnl = 0.0
        self._bars_cache = {}       # (minutes, minute) -> bars (only complete results are cached)
        self._api_m1 = {}           # minute -> (o, h, l, c) from getCandleData backfill (today)
        self._api_day = None
        self._last_backfill = 0.0
        self._fut_api_m1 = {}       # same as _api_m1, for the NIFTY near-month future
        self._fut_api_day = None
        self._fut_last_backfill = 0.0
        self._fut_bars_cache = {}

    # ---- market data -------------------------------------------------
    def spot(self):
        return feed.get_ltp(config.INDEX_TOKEN, exchange=config.INDEX_EXCH)

    def _tok(self, expiry, strike, opt):
        r = instruments.lookup(expiry, strike, opt)
        return r

    def option(self, expiry, strike, opt):
        r = self._tok(expiry, strike, opt)
        if r is None:
            return None
        feed.subscribe([r[1]])
        v = feed.get_ltp(r[1])
        return float(v) if v is not None and v > 0 else None

    def chain(self, expiry, opt, strikes):
        toks = {}
        for k in strikes:
            r = self._tok(expiry, k, opt)
            if r:
                toks[r[1]] = int(k)
        snap = feed.snapshot(list(toks))
        feed.subscribe(list(toks))
        return {toks[t]: v for t, v in snap.items() if t in toks and v and v > 0}

    def liquid(self, expiry, strike, opt):
        return self.option(expiry, strike, opt) is not None

    def expiries(self):
        return instruments.expiries(self.today)

    def trading_sessions_until(self, expiry):
        return instruments.trading_sessions_until(self.today, expiry)

    def previous_session(self):
        return instruments.previous_trading_days(self.today, 1)[-1]

    def _candles(self, frm: datetime, to: datetime, minutes: int, exchange: str | None = None, token: str | None = None):
        interval = {1: "ONE_MINUTE", 3: "THREE_MINUTE", 5: "FIVE_MINUTE", 10: "TEN_MINUTE", 15: "FIFTEEN_MINUTE"}[minutes]
        r = orders._retry(lambda _: config.objconn.getCandleData({
            "exchange": exchange or config.INDEX_EXCH, "symboltoken": token or config.INDEX_TOKEN, "interval": interval,
            "fromdate": frm.strftime("%Y-%m-%d %H:%M"), "todate": to.strftime("%Y-%m-%d %H:%M")}), "getCandleData", retries=3)
        out = []
        for row in (r or {}).get("data") or []:
            ts = datetime.fromisoformat(str(row[0]))
            out.append((ts.replace(tzinfo=None), float(row[1]), float(row[2]), float(row[3]), float(row[4])))
        return out

    BACKFILL_EVERY = 20.0          # seconds between getCandleData gap fills (failures are retried, never cached)

    def _m1(self):
        """Completed 1-min NIFTY bars for today, minute -> (o, h, l, c).
        Primary source: bars built from WebSocket ticks (no API calls). getCandleData is used only to fill
        minutes with no tick bar or a possibly incomplete one (start-up, reconnect), at most every 20 s."""
        if self._api_day != self.today:
            self._api_day, self._api_m1 = self.today, self._load_day_bars(self.today)   # bars saved before a restart
        tick, partial = feed.index_bars(self.today)
        need = [j for j in range(0, self.minute + 1) if j not in self._api_m1 and (j not in tick or j in partial)]
        if need and time.time() - self._last_backfill >= self.BACKFILL_EVERY:
            self._last_backfill = time.time()
            d0 = datetime.combine(self.today, datetime.min.time())
            frm = d0.replace(hour=9, minute=15) + timedelta(minutes=min(need))
            for ts, o, h, l, c in self._candles(frm, d0.replace(hour=15, minute=30), 1):
                j = minute_index(ts)
                if 0 <= j <= self.minute:
                    self._api_m1[j] = (o, h, l, c)
        out = {}
        for j in range(0, self.minute + 1):
            b = self._api_m1.get(j) or tick.get(j)
            if b is not None:
                out[j] = b
        return out

    # ---- bar files: runtime/bars/YYYY-MM-DD.json  {minute: [o, h, l, c]} -----------------
    @staticmethod
    def _bars_file(d):
        return os.path.join(str(config.BARS_DIR), f"{d.isoformat()}.json")

    def _load_day_bars(self, d):
        try:
            with open(self._bars_file(d)) as fh:
                return {int(k): tuple(v) for k, v in json.load(fh).items()}
        except FileNotFoundError:
            return {}
        except Exception as e:
            print(f"[WARNING] bar file {d} unreadable: {e}")
            return {}

    def persist_bars(self):
        """Save today's complete 1-min bars (called once a minute by the engine)."""
        self._persist_fut_bars()
        try:
            tick, partial = feed.index_bars(self.today)
            keep = dict(self._api_m1) if self._api_day == self.today else {}
            for j, b in tick.items():
                if j <= self.minute and j not in partial and j not in keep:
                    keep[j] = b
            if not keep:
                return
            os.makedirs(str(config.BARS_DIR), exist_ok=True)
            f = self._bars_file(self.today)
            with open(f + ".tmp", "w") as fh:
                json.dump({str(k): list(v) for k, v in sorted(keep.items())}, fh)
            os.replace(f + ".tmp", f)
        except Exception as e:
            print(f"[WARNING] could not save bars: {e}")

    # ---- NIFTY near-month future (upsurge_ce runs on the futures chart) ---------------
    def track_future(self):
        """Subscribe the near-month NIFTY future (nearest expiry on/after today) and build its bars."""
        f = instruments.near_future(self.today)
        if f is None:
            print("[WARNING] [FUT] no NIFTY future in the scrip master - futures-chart strategies will not trade")
            return None
        if feed.future_token() != f[2]:
            feed.set_future(f[2])
            print(f"[FUT] tracking {f[1]} (token {f[2]}, expiry {f[0]})")
        return f

    @staticmethod
    def _fut_file(d):
        return os.path.join(str(config.BARS_FUT_DIR), f"{d.isoformat()}.json")

    def _load_fut_day(self, d):
        try:
            with open(self._fut_file(d)) as fh:
                return {int(k): tuple(v) for k, v in json.load(fh).items()}
        except FileNotFoundError:
            return {}
        except Exception as e:
            print(f"[WARNING] futures bar file {d} unreadable: {e}")
            return {}

    def _fut_m1(self):
        """Completed 1-min bars of the tracked future today (tick-built; getCandleData fills gaps every 20 s)."""
        tok = feed.future_token()
        if tok is None:
            return {}
        if self._fut_api_day != self.today:
            self._fut_api_day, self._fut_api_m1 = self.today, self._load_fut_day(self.today)
        tick, partial = feed.future_bars(self.today)
        need = [j for j in range(0, self.minute + 1) if j not in self._fut_api_m1 and (j not in tick or j in partial)]
        if need and time.time() - self._fut_last_backfill >= self.BACKFILL_EVERY:
            self._fut_last_backfill = time.time()
            d0 = datetime.combine(self.today, datetime.min.time())
            frm = d0.replace(hour=9, minute=15) + timedelta(minutes=min(need))
            for ts, o, h, l, c in self._candles(frm, d0.replace(hour=15, minute=30), 1, exchange=config.OPT_EXCH, token=tok):
                j = minute_index(ts)
                if 0 <= j <= self.minute:
                    self._fut_api_m1[j] = (o, h, l, c)
        out = {}
        for j in range(0, self.minute + 1):
            b = self._fut_api_m1.get(j) or tick.get(j)
            if b is not None:
                out[j] = b
        return out

    def _persist_fut_bars(self):
        try:
            if feed.future_token() is None:
                return
            tick, partial = feed.future_bars(self.today)
            keep = dict(self._fut_api_m1) if self._fut_api_day == self.today else {}
            for j, b in tick.items():
                if j <= self.minute and j not in partial and j not in keep:
                    keep[j] = b
            if not keep:
                return
            os.makedirs(str(config.BARS_FUT_DIR), exist_ok=True)
            f = self._fut_file(self.today)
            with open(f + ".tmp", "w") as fh:
                json.dump({str(k): list(v) for k, v in sorted(keep.items())}, fh)
            os.replace(f + ".tmp", f)
        except Exception as e:
            print(f"[WARNING] could not save futures bars: {e}")

    def fut_bars(self, minutes):
        key = (minutes, self.minute)
        if key in self._fut_bars_cache:
            return self._fut_bars_cache[key]
        m1 = self._fut_m1()
        bars, complete = [], True
        for j in range(0, 375 // minutes + 1):
            s0, e0 = j * minutes, min(j * minutes + minutes - 1, 374)
            if s0 > 374 or e0 > self.minute:
                break
            seg = [m1[k] for k in range(s0, e0 + 1) if k in m1]
            if len(seg) < e0 - s0 + 1:
                complete = False
                break
            bars.append((j, seg[0][0], max(b[1] for b in seg), min(b[2] for b in seg), seg[-1][3]))
        if complete:
            self._fut_bars_cache = {k: v for k, v in self._fut_bars_cache.items() if k[1] == self.minute}
            self._fut_bars_cache[key] = bars
        return bars

    def fut_history_bars(self, minutes, days):
        """Previous sessions' futures bars: saved files first; getCandleData (current contract) for days not saved."""
        days = days or 10
        tok = feed.future_token()
        prev = instruments.previous_trading_days(self.today, days)
        out = []
        for d in prev:
            saved = self._load_fut_day(d)
            if len(saved) >= 370:
                for j in range(0, 375 // minutes + 1):
                    s0, e0 = j * minutes, min(j * minutes + minutes - 1, 374)
                    seg = [saved[k] for k in range(s0, e0 + 1) if k in saved]
                    if s0 <= 374 and seg:
                        out.append((d.isoformat(), j, seg[0][0], max(b[1] for b in seg), min(b[2] for b in seg), seg[-1][3]))
                continue
            if tok is None:
                continue
            d0 = datetime.combine(d, datetime.min.time())
            for ts, o, h, l, c in self._candles(d0.replace(hour=9, minute=15), d0.replace(hour=15, minute=30), minutes,
                                                exchange=config.OPT_EXCH, token=tok):
                s0 = minute_index(ts)
                if 0 <= s0 <= 374:
                    out.append((d.isoformat(), s0 // minutes, o, h, l, c))
        return out

    # ---- WebSocket chain pre-subscription -------------------------------------
    def prewarm_chains(self):
        """Subscribe CE/PE strikes ATM +/- CHAIN_WS_RANGE of the nearest 2 expiries, so the 09:19-09:20
        chain reads (strangle60, btst9) and option LTPs come from the WebSocket, not REST quotes."""
        spot = self.spot()
        if spot is None:
            return
        atm = int(round(spot / 50) * 50)
        if getattr(self, "_chain_centre", None) is not None and abs(atm - self._chain_centre) < 500:
            return
        if len(getattr(feed, "_subs", {})) > 800:              # Angel WebSocket allows ~1000 tokens per session
            print("[WARNING] [WS] 800+ tokens already subscribed - chain not re-centred (REST quotes fill gaps)")
            return
        self._chain_centre = atm
        toks = []
        for e in self.expiries()[:2]:
            for k in range(atm - config.CHAIN_WS_RANGE, atm + config.CHAIN_WS_RANGE + 50, 50):
                for opt in ("CE", "PE"):
                    r = self._tok(e, k, opt)
                    if r:
                        toks.append(r[1])
        feed.subscribe(toks)
        print(f"[WS] chain pre-subscribed around {atm}: {len(toks)} option tokens")

    def spot_bars(self, minutes):
        key = (minutes, self.minute)
        if key in self._bars_cache:
            return self._bars_cache[key]
        m1 = self._m1()
        bars, complete = [], True
        for j in range(0, 375 // minutes + 1):
            s = j * minutes
            e = min(s + minutes - 1, 374)
            if s > 374 or e > self.minute:                    # completed bars only
                break
            seg = [m1[k] for k in range(s, e + 1) if k in m1]
            if len(seg) < e - s + 1:          # a gap: return only the unbroken run before it (ST10 needs bars in order)
                complete = False
                break
            bars.append((j, seg[0][0], max(b[1] for b in seg), min(b[2] for b in seg), seg[-1][3]))
        if complete:
            self._bars_cache = {k: v for k, v in self._bars_cache.items() if k[1] == self.minute}
            self._bars_cache[key] = bars
        return bars

    def spot_history_bars(self, minutes, days):
        """Previous sessions' bars: saved bar files first (complete days), getCandleData only for days not saved."""
        days = days or 20
        prev = instruments.previous_trading_days(self.today, days)
        out, rest_days = [], 0
        for d in prev:
            saved = self._load_day_bars(d)
            if len(saved) >= 370:
                for j in range(0, 375 // minutes + 1):
                    s0, e0 = j * minutes, min(j * minutes + minutes - 1, 374)
                    seg = [saved[k] for k in range(s0, e0 + 1) if k in saved]
                    if s0 <= 374 and seg:
                        out.append((d.isoformat(), j, seg[0][0], max(b[1] for b in seg), min(b[2] for b in seg), seg[-1][3]))
                continue
            rest_days += 1
            d0 = datetime.combine(d, datetime.min.time())     # one call per day keeps within the API's range limits
            for ts, o, h, l, c in self._candles(d0.replace(hour=9, minute=15), d0.replace(hour=15, minute=30), minutes):
                s0 = minute_index(ts)
                if 0 <= s0 <= 374:
                    out.append((d.isoformat(), s0 // minutes, o, h, l, c))
        if rest_days:
            print(f"[HISTORY] {len(prev) - rest_days} day(s) from saved bars, {rest_days} via getCandleData")
        return out

    # ---- orders --------------------------------------------------------
    def _deferred_ids(self):
        return {d["id"] for d in self.st["deferred_exits"]}

    def open_leg(self, leg: Leg, reason: str):
        if not _market_open_now():
            print(f"[{leg.strategy}] {reason}: market closed - entry skipped")
            return None
        r = self._tok(leg.expiry, leg.strike, leg.opt)
        if r is None:
            print(f"[WARNING] [{leg.strategy}] no instrument for {leg.expiry} {leg.strike}{leg.opt} - entry skipped")
            return None
        leg.symbol, leg.token = r
        feed.subscribe([leg.token])
        q, avg = orders.execute(leg.symbol, leg.token, leg.qty, leg.side, leg.tag)
        if not q or avg is None:
            print(f"[ERROR] [{leg.strategy}] ENTRY FAILED {leg.symbol} ({reason})")
            return None
        leg.qty = int(q)
        leg.entry_price = float(avg)
        leg.entry_dt = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
        Strategy.set_stops(leg)
        if config.PLACE_BROKER_SL and leg.disaster_sl:
            leg.broker_sl_oid = orders.place_stoploss(leg.symbol, leg.token, leg.qty, leg.disaster_sl, leg.tag,
                                                      side=_exit_side(leg))
        store.put_leg(self.st, leg)
        print(f"[ENTRY] [{leg.strategy}] {reason} {leg.side} {leg.symbol} qty={leg.qty} @ {leg.entry_price} "
              f"SL(close)={leg.sl} disaster={leg.disaster_sl} ref={leg.meta.get('ref_price')}")
        return leg

    def close_leg(self, leg: Leg, reason: str) -> bool:
        if leg.status != "OPEN" or leg.id in self._deferred_ids():
            return False
        if not _market_open_now():
            self.st["deferred_exits"].append({"id": leg.id, "reason": reason})
            store.save(self.st)
            print(f"[{leg.strategy}] {reason} on {leg.symbol} after the close - will exit at the next open")
            return True
        # a resting broker SL may already have filled
        if leg.broker_sl_oid and not config.DRY_RUN:
            status, avg = orders.sl_status(leg.broker_sl_oid)
            if status == "complete":
                self.record_broker_sl_fill(leg, avg)
                return True
            orders.cancel(leg.broker_sl_oid, "STOPLOSS")
        q, avg = orders.execute(leg.symbol, leg.token, leg.qty, _exit_side(leg), leg.tag, emergency=reason.startswith("EMERGENCY"))
        if not q:
            print(f"[ERROR] [{leg.strategy}] EXIT FAILED {leg.symbol} ({reason}) - STILL OPEN, CHECK THE BROKER")
            return False
        self._finish(leg, avg, reason)
        return True

    def record_broker_sl_fill(self, leg: Leg, avg):
        self._finish(leg, avg, "BROKER_SL")

    def _finish(self, leg, price, reason):
        leg.status = "CLOSED"
        leg.exit_price = None if price is None else float(price)
        leg.exit_dt = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
        leg.exit_reason = reason
        net = journal.record(self.st, leg)
        store.put_leg(self.st, leg)
        print(f"[EXIT] [{leg.strategy}] {reason} {_exit_side(leg)} {leg.symbol} qty={leg.qty} @ {leg.exit_price} "
              f"(entry {leg.entry_price}) net Rs {net:,.0f}")

    def run_deferred_exits(self):
        pend, self.st["deferred_exits"] = self.st["deferred_exits"], []
        store.save(self.st)
        open_by_id = {l.id: l for l in store.legs(self.st)}
        for d in pend:
            leg = open_by_id.get(d["id"])
            if leg:
                self.close_leg(leg, d["reason"] + "_NEXT_OPEN")

    def refresh_broker_sls(self):
        """Resting SLs are DAY orders: re-place them each morning for overnight legs."""
        for leg in store.legs(self.st):
            if config.PLACE_BROKER_SL and leg.disaster_sl:
                status, _ = orders.sl_status(leg.broker_sl_oid)
                if status in ("open", "trigger pending", "pending", "modified"):
                    continue                     # still resting (restart during the day)
                leg.broker_sl_oid = orders.place_stoploss(leg.symbol, leg.token, leg.qty, leg.disaster_sl, leg.tag,
                                                          side=_exit_side(leg))
                store.put_leg(self.st, leg)

    def open_legs(self, strategy):
        dids = self._deferred_ids()
        return [l for l in store.legs(self.st) if l.strategy == strategy and l.id not in dids]

    # ---- state / risk / logging ------------------------------------------
    def sstate(self, strategy):
        return self.st["sstates"].setdefault(strategy, {})

    def save(self):
        store.save(self.st)

    def can_enter(self, strategy, lots):
        return guard.can_enter(self, strategy, lots)

    def log(self, msg):
        print(msg)
