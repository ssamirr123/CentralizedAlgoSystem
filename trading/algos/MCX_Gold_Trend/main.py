"""
MCX_Gold_Trend entry point (paper only). Start before 09:00 on MCX trading days; it stops after the MCX close.
Flow: login -> pick the GOLDM (and SILVERM) contract -> rebuild RSI/ATR from ~45 days of 1-minute history -> trade
each instrument's live 1-minute bars with its own core.GoldTrendCore -> flat at 23:30 -> P&L report -> exit.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))

import config  # noqa: E402
import log_setup  # noqa: E402

log_setup.init()

import json  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402

from trading.common.utils import write_pid_file  # noqa: E402

write_pid_file(config.ALGO_NAME)

import feed  # noqa: E402
try:
    from trading.common import fill_log  # noqa: E402
except Exception:                                  # best effort
    fill_log = None
try:
    from trading.common.angel_rate_limit import wait as _angel_wait
except Exception:            # pacing is best effort
    def _angel_wait(kind):
        return 0.0
import instruments  # noqa: E402
import journal  # noqa: E402
import monitor  # noqa: E402
from core import GoldTrendCore  # noqa: E402

try:
    from trading.common.utils import is_stop_requested  # noqa: E402
except Exception:
    def is_stop_requested(_):
        return False


def login():
    from SmartApi import SmartConnect
    import pyotp
    for attempt in range(1, 4):
        try:
            obj = SmartConnect(api_key=config.apikey)
            obj.generateSession(config.clientid, config.mpin, pyotp.TOTP(config.token).now())
            print("[LOGIN] Connection Established"); return obj
        except Exception as e:
            print(f"[ERROR] login attempt {attempt}/3: {type(e).__name__}"); time.sleep(2)
    return None


HISTORY_BACKOFF = (3, 6, 12, 20, 30, 30)   # seconds between getCandleData retries (Angel's "exceeding access rate"
                                          # lasts several seconds when NEP/SEP/Gold all start at 09:00)
REWARM_EVERY = 300                         # if the warm-up came up short, fetch the history again this often (seconds)


def history(sym_token: str, days: int):
    """1-minute bars of the trading contract for the last `days` calendar days (Angel allows 30 days per call)."""
    out, end = [], datetime.now()
    start = end - timedelta(days=days)
    frm = start
    while frm < end:
        to = min(frm + timedelta(days=25), end)
        n = len(HISTORY_BACKOFF) + 1
        for attempt in range(1, n + 1):
            try:
                _angel_wait("history")
                r = config.objconn.getCandleData({"exchange": config.EXCH, "symboltoken": sym_token, "interval": "ONE_MINUTE",
                                                  "fromdate": frm.strftime("%Y-%m-%d %H:%M"), "todate": to.strftime("%Y-%m-%d %H:%M")})
                for row in (r or {}).get("data") or []:
                    ts = datetime.fromisoformat(str(row[0])[:19])
                    out.append((ts, float(row[1]), float(row[2]), float(row[3]), float(row[4])))
                break
            except Exception as e:
                print(f"[API RETRY] getCandleData {attempt}/{n}: {e}")
                if attempt == n:
                    print(f"[WARNING] history {frm:%d %b}-{to:%d %b} not received - warm-up will be short (retried in {REWARM_EVERY // 60} min)")
                else:
                    time.sleep(HISTORY_BACKOFF[attempt - 1])
        frm = to; time.sleep(1.2)
    return sorted(set(out))


class Leg:
    """One traded instrument: its contract, core, and bookkeeping."""

    def __init__(self, ins: dict, exp, sym: str, tok: str):
        self.ins = ins
        self.key, self.name, self.strategy = ins["key"], ins["name"], ins["strategy"]
        self.mult, self.lots = ins["mult"], ins["lots"]
        self.exp, self.sym, self.tok = exp, sym, str(tok)
        self.core = self.new_core()
        self.warm_at = 0.0                 # time.time() of the last warm-up
        self.last_bar = None
        self.ts_prev = None
        self.eow_done = False

    def new_core(self):
        return GoldTrendCore(ws=config.WINDOW_START, we=config.WINDOW_END, rsi_n=config.RSI_N, atr_n=config.ATR_N,
                             up=config.RSI_UP, dn=config.RSI_DN, rnd=config.ROUND, tick=self.ins["tick"],
                             warmup_bars=config.WARMUP_BARS)

    @property
    def warm(self) -> bool:
        return self.core.nh > config.WARMUP_BARS

    def warm_up(self, fetch=None):
        """Fresh core from the last HISTORY_DAYS of 1-minute history (no trading during it)."""
        fetch = fetch or history
        core = self.new_core(); core.trading = False
        hist = fetch(self.tok, config.HISTORY_DAYS)
        for b in hist: core.on_bar(*b)
        core.trading = True
        self.core = core; self.warm_at = time.time()
        if hist: self.ts_prev = self.last_bar = hist[-1][0]
        print(f"[WARMUP] {self.name}: {len(hist)} 1-min bars, {core.nh} hourly candles, RSI {core.rsi if core.rsi is None else round(core.rsi, 1)}, "
              f"ATR {core.atr if core.atr is None else round(core.atr, 1)}"
              + ("" if self.warm else f" - NOT enough history yet ({config.WARMUP_BARS + 1} needed): retrying in {REWARM_EVERY // 60} min"))
        return self.warm

    def mtm(self) -> float:
        lp = feed.last_price(self.tok); p = self.core.pos
        return (lp - p["entry"]) * p["dir"] * self.mult * self.lots if (p and lp) else 0.0


def load_state():
    """{key: {contract, last_bar, pend, pos}} for today; the pre-silver flat format is read as the gold leg."""
    try:
        with open(config.STATE_FILE) as fh:
            st = json.load(fh)
    except Exception:
        return {}
    if st.get("day") != date.today().isoformat():
        return {}
    if "legs" in st:
        return st["legs"] or {}
    return {"gold": {k: st.get(k) for k in ("contract", "last_bar", "pend", "pos")}}


def save_state(legs):
    try:
        os.makedirs(config.RUNTIME_DIR, exist_ok=True)
        tmp = f"{config.STATE_FILE}.tmp"
        with open(tmp, "w") as fh:
            json.dump({"day": date.today().isoformat(),
                       "legs": {l.key: {"contract": l.sym, "last_bar": l.last_bar.isoformat() if l.last_bar else None,
                                        "pend": l.core.pend, "pos": l.core.pos} for l in legs}}, fh)
        os.replace(tmp, config.STATE_FILE)
    except Exception as e:
        print(f"[WARNING] state save failed: {e}")


def report():
    t = date.today(); names = [i["strategy"] for i in config.INSTRUMENTS]
    print("[REPORT] " + journal.format_summary(journal.summary(t.isoformat(), t.isoformat()), f"P&L by strategy {t} ({'PAPER' if config.DRY_RUN else 'LIVE'})", names))
    print("[REPORT] " + journal.format_summary(journal.summary(t.replace(day=1).isoformat(), t.isoformat()), f"P&L by strategy {t:%B %Y} (month to date)", names))


def log_fill(leg, kind, why, side, ref, fill):
    """Paper: ref = the level the rules use, signal = live LTP when we acted, fill = the simulated fill."""
    if fill_log is not None:
        fill_log.record(config.RUNTIME_DIR, config.ALGO_NAME, "PAPER" if config.DRY_RUN else "LIVE", leg.strategy, kind, why,
                        leg.sym, side, leg.lots * leg.mult, signal_px=feed.last_price(leg.tok), fill_px=fill, ref_px=ref)


def handle(ev, leg):
    t = ev["type"]; side = {1: "LONG", -1: "SHORT"}.get(ev.get("dir"), ""); tag = f"[{leg.name}]"
    if t == "PENDING":
        print(f"[SIGNAL] {tag} {side} setup (RSI {ev['rsi']}, ATR {ev['atr']}) -> entry order {ev['level']:.0f}, R {ev['R']:.0f}")
    elif t == "CANCEL":
        print(f"[CANCEL] {tag} pending entry cancelled ({ev['reason']})")
    elif t == "ENTRY":
        log_fill(leg, "ENTRY", "BREAKOUT", "BUY" if ev["dir"] == 1 else "SELL", ev["price"], ev["price"])
        print(f"[DRY RUN] [ENTRY] {side} {leg.lots} lot {leg.sym} @ {ev['price']:.0f} stop {ev['stop']:.0f} (R {ev['R']:.0f})")
    elif t == "LADDER":
        print(f"[LADDER] {tag} {ev['k']}R reached -> stop {ev['stop']:.0f}")
    elif t == "EXIT":
        when = (leg.ts_prev if ev.get("at_prev_bar") and leg.ts_prev else datetime.fromisoformat(ev["ts"])).isoformat(timespec="minutes")
        net = journal.record(leg.sym, ev, when, strategy=leg.strategy, mult=leg.mult, lots=leg.lots)
        log_fill(leg, "EXIT", ev["why"], "SELL" if ev["dir"] == 1 else "BUY", ev["price"], ev["price"])
        print(f"[DRY RUN] [EXIT] {side} {leg.sym} {ev['why']} @ {ev['price']:.0f} (entry {ev['entry']:.0f}) net Rs {net:,.0f}")


def main():
    if not config.DRY_RUN:
        print("[STARTUP] GOLD_LIVE=true is not supported yet - this algo is paper-only until live order handling is built. Exiting.")
        return 1
    names = " + ".join(f"{i['name']} {i['lots']} lot" for i in config.INSTRUMENTS)
    print(f"[STARTUP] {config.ALGO_NAME} | {names} | window {config.WINDOW_START // 60:02d}:{config.WINDOW_START % 60:02d}-"
          f"{config.WINDOW_END // 60:02d}:{config.WINDOW_END % 60:02d} | DRY_RUN={config.DRY_RUN}")
    monitor.start()
    config.objconn = login()
    while config.objconn is None:
        print("[STARTUP] no broker session - retrying in 10s"); time.sleep(10); config.objconn = login()
    from trading.common.scrip_master import load_scrip_master
    rows = load_scrip_master()
    legs = []
    for ins in config.INSTRUMENTS:
        pick = instruments.pick(instruments.futures(ins["name"], rows))
        if pick is None:
            print(f"[ERROR] no {ins['name']} future found in the scrip master - skipping it"); continue
        exp, sym, tok = pick
        print(f"[INSTR] trading {sym} (token {tok}, expiry {exp}, roll when <= {config.ROLL_DAYS} days left)")
        legs.append(Leg(ins, exp, sym, tok)); feed.register(sym, tok)
    if not legs:
        print("[ERROR] no MCX future to trade - exiting"); return 1
    feed.start()
    # ---- warm-up: indicators from history (no trading), then restore today's open position / pending order ----
    st = load_state()
    for leg in legs:
        leg.warm_up(); core = leg.core
        s = st.get(leg.key) or {}
        if s.get("contract") == leg.sym:
            core.restore(s.get("pend"), s.get("pos"))
            if core.pos: print(f"[STATE] {leg.name} resumed open position {core.pos}")
            if core.pend: print(f"[STATE] {leg.name} resumed pending {'LONG' if core.pend['dir'] == 1 else 'SHORT'} entry at {core.pend['level']:.0f}, R {core.pend['R']:.0f}")
    while not config.kill_switch:
        now = datetime.now(); tod = now.hour * 60 + now.minute
        for leg in legs:
            if (not leg.warm and not leg.core.pos and not leg.core.pend and tod < config.WINDOW_END
                    and time.time() - leg.warm_at >= REWARM_EVERY):
                leg.warm_up()                  # short warm-up (history refused at start-up): rebuild from fresh history
            for b in feed.completed(leg.last_bar, now, leg.tok):
                for ev in leg.core.on_bar(*b): handle(ev, leg)
                leg.ts_prev = leg.last_bar = b[0]
            if not leg.eow_done and tod >= config.WINDOW_END and (leg.core.pos or leg.core.pend):
                for ev in leg.core.force_window_end(now): handle(ev, leg)
                leg.eow_done = True
        today_s = journal.summary(date.today().isoformat(), date.today().isoformat())
        monitor.realised, monitor.trades = today_s["net"], today_s["trades"]
        monitor.day_pnl = sum(l.mtm() for l in legs)   # Live P&L = open positions only; realised -> Day P&L
        monitor.set_strategies(today_s.get("by", {}), {l.strategy: l.mtm() for l in legs},
                               {l.strategy: int(bool(l.core.pos)) for l in legs})
        save_state(legs)
        if (now.hour, now.minute) >= config.SESSION_END:
            print("[STARTUP] STRATEGY STOPPED - after the MCX close, stopping for the day"); report(); break
        if is_stop_requested(config.ALGO_NAME):
            print("[STARTUP] STRATEGY STOPPED - stop requested by the control centre"); report(); break
        time.sleep(1)
    monitor.stop("STOPPED")
    print("[STARTUP] SHUTTING DOWN")
    return 0


if __name__ == "__main__":
    sys.exit(main())
