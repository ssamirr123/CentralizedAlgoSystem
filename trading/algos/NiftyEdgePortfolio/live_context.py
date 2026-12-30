"""
Live implementation of context.Context: Angel One prices + orders (or paper fills in DRY_RUN).
"""
from __future__ import annotations

try:
    from trading.common import fill_log
except Exception:          # logging is best effort
    fill_log = None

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


def _order_time(o) -> float | None:
    for k in ("updatetime", "exchtime", "exchorderupdatetime"):
        v = str(o.get(k) or "").strip()
        for fmt in ("%d-%b-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y %H:%M:%S"):
            try:
                return datetime.strptime(v, fmt).timestamp()
            except ValueError:
                pass
    return None


def _match_fills(book, intent) -> tuple[int, float | None, bool]:
    """(filled qty, avg price, still_working) of today's broker orders for this intent (same token/side/tag,
    placed no earlier than 30 s before the intent was written)."""
    q_tot, val, working = 0, 0.0, False
    for o in book or []:
        if str(o.get("symboltoken")) != str(intent["token"]) or str(o.get("transactiontype", "")).upper() != intent["side"]:
            continue
        if intent["tag"] and str(o.get("ordertag") or "")[:20] != intent["tag"]:
            continue
        if str(o.get("variety", "")).upper() == "STOPLOSS":
            continue
        t = _order_time(o)
        if t is not None and t < intent["ts"] - 30:
            continue
        st = str(o.get("status", "")).lower()
        try:
            q = int(float(o.get("filledshares") or 0)); avg = float(o.get("averageprice") or 0)
        except Exception:
            q, avg = 0, 0.0
        if st in ("open", "pending", "trigger pending", "modified", "open pending", "validation pending", "put order req received"):
            working = True
        if q > 0 and avg > 0:
            q_tot += q; val += q * avg
    return q_tot, (val / q_tot if q_tot else None), working


def _alert_once_ctx(ctx, key, msg):
    seen = ctx.__dict__.setdefault("_alerted", set())
    if key in seen:
        return
    seen.add(key)
    print(msg)


def _market_open_now() -> bool:
    now = datetime.now()
    return (9, 15) <= (now.hour, now.minute) and (now.hour, now.minute, now.second) <= (15, 29, 50)



_NO = object()


def _log_fill(leg, kind, reason, side, fill_px, ref_px=None, signal=_NO, latency=_NO):
    """One row in runtime/fills.csv: signal (LTP when the order went in) vs fill. Never raises."""
    if fill_log is None:
        return
    try:
        sig, lat = orders.last_exec()
        fill_log.record(config.RUNTIME_DIR, config.ALGO_NAME, "PAPER" if config.DRY_RUN else "LIVE", leg.strategy, kind,
                        reason, leg.symbol, side, leg.qty, signal_px=sig if signal is _NO else signal, fill_px=fill_px,
                        ref_px=ref_px, latency_ms=lat if latency is _NO else latency)
    except Exception as e:
        print(f"[FILL LOG] {e}")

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

    def _candles(self, frm: datetime, to: datetime, minutes: int, exchange: str | None = None, token: str | None = None,
                 retries: int | None = None):
        interval = {1: "ONE_MINUTE", 3: "THREE_MINUTE", 5: "FIVE_MINUTE", 10: "TEN_MINUTE", 15: "FIFTEEN_MINUTE"}[minutes]
        r = orders._retry(lambda _: config.objconn.getCandleData({
            "exchange": exchange or config.INDEX_EXCH, "symboltoken": token or config.INDEX_TOKEN, "interval": interval,
            "fromdate": frm.strftime("%Y-%m-%d %H:%M"), "todate": to.strftime("%Y-%m-%d %H:%M")}), "getCandleData",
            retries=retries or config.HISTORY_RETRIES, delay=config.HISTORY_RETRY_DELAY, api=True)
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
            for ts, o, h, l, c in self._candles(frm, d0.replace(hour=15, minute=30), 1, retries=2):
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
            for ts, o, h, l, c in self._candles(frm, d0.replace(hour=15, minute=30), 1, exchange=config.OPT_EXCH, token=tok,
                                                retries=2):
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
        """Previous sessions' futures bars (current near-month contract): saved files first; a missing day is
        downloaded once as 1-min bars and saved, so it is never fetched again."""
        return self._history(minutes, days or 10, fut=True)

    # ---- WebSocket chain pre-subscription -------------------------------------
    def prewarm_chains(self):
        """Subscribe CE/PE strikes ATM +/- CHAIN_WS_RANGE of the nearest 2 expiries, so the 09:19-09:20
        chain reads (strangle60, btst9) and option LTPs come from the WebSocket, not REST quotes."""
        spot = self.spot()
        if spot is None:
            return
        step = getattr(config, "STRIKE_STEP", 50)
        atm = int(round(spot / step) * step)
        if getattr(self, "_chain_centre", None) is not None and abs(atm - self._chain_centre) < getattr(config, "CHAIN_RECENTRE_POINTS", 500):
            return
        if len(getattr(feed, "_subs", {})) > 800:              # Angel WebSocket allows ~1000 tokens per session
            print("[WARNING] [WS] 800+ tokens already subscribed - chain not re-centred (REST quotes fill gaps)")
            return
        self._chain_centre = atm
        toks = []
        for e in self.expiries()[:2]:
            for k in range(atm - config.CHAIN_WS_RANGE, atm + config.CHAIN_WS_RANGE + step, step):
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
        """Previous sessions' bars: saved bar files first; a missing day is downloaded once as 1-min bars and saved."""
        return self._history(minutes, days or 20, fut=False)

    # ---- history: saved files, download-once, end-of-day backfill ---------------
    @staticmethod
    def _aggregate(d, m1, minutes):
        out = []
        for j in range(0, 375 // minutes + 1):
            s0, e0 = j * minutes, min(j * minutes + minutes - 1, 374)
            seg = [m1[k] for k in range(s0, e0 + 1) if k in m1]
            if s0 <= 374 and seg:
                out.append((d.isoformat(), j, seg[0][0], max(b[1] for b in seg), min(b[2] for b in seg), seg[-1][3]))
        return out

    def _save_day(self, d, bars, fut):
        folder = config.BARS_FUT_DIR if fut else config.BARS_DIR
        os.makedirs(str(folder), exist_ok=True)
        f = self._fut_file(d) if fut else self._bars_file(d)
        with open(f + ".tmp", "w") as fh:
            json.dump({str(k): list(v) for k, v in sorted(bars.items())}, fh)
        os.replace(f + ".tmp", f)

    def _download_day(self, d, fut):
        """One getCandleData call: a whole past session as 1-min bars, saved to the bar files when it came back."""
        kw = {}
        if fut:
            tok = feed.future_token()
            if tok is None:
                return {}
            kw = dict(exchange=config.OPT_EXCH, token=tok)
        d0 = datetime.combine(d, datetime.min.time())
        bars = {}
        for ts, o, h, l, c in self._candles(d0.replace(hour=9, minute=15), d0.replace(hour=15, minute=30), 1, **kw):
            j = minute_index(ts)
            if 0 <= j <= 374:
                bars[j] = (o, h, l, c)
        if bars:
            try:
                self._save_day(d, bars, fut)
            except Exception as e:
                print(f"[WARNING] [HISTORY] could not save {d} bars: {e}")
        return bars

    def _day_m1(self, d, fut):
        """(1-min bars, downloaded?, ok?) for a past session. ok = a full saved day, or whatever the API returned
        for that day (a short session such as Muhurat stays short); not ok = nothing usable (the download failed)."""
        saved = self._load_fut_day(d) if fut else self._load_day_bars(d)
        if len(saved) >= 370:
            return saved, False, True
        if fut and feed.future_token() is None:
            return saved, False, bool(saved)
        got = self._download_day(d, fut)
        if got:
            return (got if len(got) >= len(saved) else saved), True, True
        return saved, True, False

    def _history(self, minutes, days, fut):
        prev = instruments.previous_trading_days(self.today, days)
        out, fetched, missing = [], 0, []
        for d in prev:
            m1, dl, ok = self._day_m1(d, fut)
            fetched += dl
            if not ok:
                missing.append(d.isoformat())
            out += self._aggregate(d, m1, minutes)
        self.history_missing = missing          # upsurge warm-up reports NOT READY while any day is missing
        if fetched or missing:
            print(f"[HISTORY] {'future' if fut else 'spot'}: {len(prev) - fetched} day(s) from saved bars, {fetched} downloaded"
                  + (f" - MISSING {', '.join(missing)}" if missing else " and saved"))
        return out

    def backfill_history(self, days=None, fut_days=None):
        """After the close: download and save every recent session (today included) that has no complete bar file,
        spot and future, paced by HISTORY_MIN_INTERVAL - so the next morning's warm-up needs no getCandleData calls."""
        jobs = []
        for fut, n in ((False, days or config.HISTORY_BACKFILL_DAYS), (True, fut_days or config.HISTORY_BACKFILL_FUT_DAYS)):
            if fut and feed.future_token() is None:
                continue
            sessions = instruments.previous_trading_days(self.today, n - 1) + [self.today]
            for d in sessions:
                saved = self._load_fut_day(d) if fut else self._load_day_bars(d)
                if len(saved) < 370:
                    jobs.append((d, fut))
        if not jobs:
            print("[HISTORY] end-of-day backfill: all recent sessions already saved (no download needed)")
            return 0, []
        done, failed = 0, []
        for d, fut in jobs:
            if self._download_day(d, fut):
                done += 1
            else:
                failed.append(f"{'fut ' if fut else ''}{d.isoformat()}")
        print(f"[HISTORY] end-of-day backfill: {done} of {len(jobs)} missing day(s) downloaded and saved"
              + (f" - FAILED {', '.join(failed)} (retried at the next close or morning warm-up)" if failed else ""))
        return done, failed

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
        self._intent_start(leg, "ENTRY", leg.side, reason)
        q, avg = orders.execute(leg.symbol, leg.token, leg.qty, leg.side, leg.tag)
        self._intent_end(leg.id, "ENTRY")
        if not q or avg is None:
            store.save(self.st)
            print(f"[ERROR] [{leg.strategy}] ENTRY FAILED {leg.symbol} ({reason})")
            return None
        leg.qty = int(q)
        leg.entry_price = float(avg)
        leg.entry_dt = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
        _log_fill(leg, "ENTRY", reason, leg.side, avg, leg.meta.get("ref_price"))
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
        if self._has_intent(leg.id, "EXIT"):
            _alert_once_ctx(self, f"exit-pending-{leg.id}",
                            f"[CRITICAL] [RECOVERY] {leg.strategy} {leg.symbol}: an exit order from before a restart is unresolved - "
                            f"NOT sending another ({reason}). Check the broker order book.")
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
        self._intent_start(leg, "EXIT", _exit_side(leg), reason)
        q, avg = orders.execute(leg.symbol, leg.token, leg.qty, _exit_side(leg), leg.tag, emergency=reason.startswith("EMERGENCY"))
        self._intent_end(leg.id, "EXIT")
        if not q:
            store.save(self.st)
            print(f"[ERROR] [{leg.strategy}] EXIT FAILED {leg.symbol} ({reason}) - STILL OPEN, CHECK THE BROKER")
            return False
        _log_fill(leg, "EXIT", reason, _exit_side(leg), avg, leg.meta.get("exit_ref_price"))
        self._finish(leg, avg, reason)
        return True

    # ---- restart safety: write-ahead order intents ------------------------
    # An intent is saved to state.json BEFORE an entry/exit order is sent and removed (in the same save as the
    # leg update) after it returns. If the process dies in between, the next start finds the intent and checks
    # the broker order book instead of sending the order again (resolve_pending_orders).
    def _intent_start(self, leg: Leg, action: str, side: str, reason: str):
        self.st.setdefault("pending_orders", []).append({
            "leg_id": leg.id, "action": action, "side": side, "symbol": leg.symbol, "token": leg.token,
            "qty": int(leg.qty), "tag": (leg.tag or "")[:20], "reason": reason, "ts": time.time(), "leg": leg.to_dict()})
        store.save(self.st)

    def _intent_end(self, leg_id: str, action: str):
        self.st["pending_orders"] = [i for i in self.st.get("pending_orders", []) if not (i["leg_id"] == leg_id and i["action"] == action)]

    def _has_intent(self, leg_id: str, action: str) -> bool:
        return any(i["leg_id"] == leg_id and i["action"] == action for i in self.st.get("pending_orders", []))

    def resolve_pending_orders(self, min_age: float = 0.0) -> bool:
        """Called at start-up (and by the reconcile loop while unresolved). Returns True when nothing is pending.
        LIVE: match each intent to today's broker orders (same token, side, ordertag, placed after the intent) and
        apply the fill (entry -> leg opened, exit -> leg closed) instead of re-sending. No matching order -> it was
        never sent -> dropped. Broker unreachable / order still working / partial fill -> kept, new entries blocked.
        DRY_RUN: paper orders never reach a broker -> the intent is dropped (the leg stays as last saved)."""
        now = time.time()
        pend = [i for i in self.st.get("pending_orders", []) if now - i.get("ts", 0) >= min_age]
        if not pend:
            return not self.st.get("pending_orders")
        young = [i for i in self.st.get("pending_orders", []) if i not in pend]
        if config.DRY_RUN:
            for i in pend:
                print(f"[RECOVERY] (paper) dropped unfinished {i['action']} {i['side']} {i['symbol']} from before the restart - leg kept as last saved")
            self.st["pending_orders"] = young
            store.save(self.st)
            return True
        book = orders.orderbook_or_none()
        if book is None:
            self.block_new = True
            _alert_once_ctx(self, "recovery-nobook", f"[CRITICAL] [RECOVERY] {len(pend)} order(s) from before the restart unresolved and the "
                                                     f"order book is unavailable - new entries blocked, those legs will not be re-sent")
            return False
        left = []
        for i in pend:
            q, avg, working = _match_fills(book, i)
            if working:
                left.append(i)
                print(f"[CRITICAL] [RECOVERY] {i['action']} {i['side']} {i['symbol']} from before the restart is still working at the broker - not re-sent")
                continue
            if q == 0:
                print(f"[RECOVERY] {i['action']} {i['side']} {i['symbol']} was never sent (no broker order) - dropped")
                continue
            if q < int(i["qty"]):
                left.append(i)
                print(f"[CRITICAL] [RECOVERY] {i['action']} {i['symbol']} PARTIAL fill {q}/{i['qty']} before the restart - "
                      f"new entries blocked, fix it at the broker")
                continue
            if i["action"] == "ENTRY":
                leg = Leg.from_dict(i["leg"])
                leg.qty, leg.entry_price = int(q), float(avg)
                leg.entry_dt = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
                Strategy.set_stops(leg)
                store.put_leg(self.st, leg)
                print(f"[RECOVERY] entry {leg.side} {leg.symbol} qty={q} @ {avg} found at the broker - leg restored (not re-sent)")
            else:
                leg = next((l for l in store.legs(self.st) if l.id == i["leg_id"]), None)
                if leg is not None:
                    self._finish(leg, avg, f"{i['reason']}_RECOVERED")
                print(f"[RECOVERY] exit {i['side']} {i['symbol']} qty={q} @ {avg} found at the broker - leg closed (not re-sent)")
        self.st["pending_orders"] = young + left
        store.save(self.st)
        if left:
            self.block_new = True
            _alert_once_ctx(self, "recovery-left", f"[CRITICAL] [RECOVERY] {len(left)} order(s) from before the restart need a manual check - new entries blocked")
        return not left

    def record_broker_sl_fill(self, leg: Leg, avg):
        _log_fill(leg, "EXIT", "BROKER_SL", _exit_side(leg), avg, leg.disaster_sl, signal=leg.disaster_sl, latency=None)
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
