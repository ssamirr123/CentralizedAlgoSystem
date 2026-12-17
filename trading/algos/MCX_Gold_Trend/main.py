"""
MCX_Gold_Trend entry point (paper only). Start before 09:00 on MCX trading days; it stops after the MCX close.
Flow: login -> pick the GOLDM contract -> rebuild RSI/ATR from ~30 days of 1-minute history -> trade the live
1-minute bars with core.GoldTrendCore -> flat at 23:30 -> P&L report -> exit.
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


def history(sym_token: str, days: int):
    """1-minute bars of the trading contract for the last `days` calendar days (Angel allows 30 days per call)."""
    out, end = [], datetime.now()
    start = end - timedelta(days=days)
    frm = start
    while frm < end:
        to = min(frm + timedelta(days=25), end)
        for attempt in range(1, 4):
            try:
                _angel_wait("history")
                r = config.objconn.getCandleData({"exchange": config.EXCH, "symboltoken": sym_token, "interval": "ONE_MINUTE",
                                                  "fromdate": frm.strftime("%Y-%m-%d %H:%M"), "todate": to.strftime("%Y-%m-%d %H:%M")})
                for row in (r or {}).get("data") or []:
                    ts = datetime.fromisoformat(str(row[0])[:19])
                    out.append((ts, float(row[1]), float(row[2]), float(row[3]), float(row[4])))
                break
            except Exception as e:
                print(f"[API RETRY] getCandleData {attempt}/3: {e}"); time.sleep(2 * attempt)
        frm = to; time.sleep(1.2)
    return sorted(set(out))


def load_state():
    try:
        with open(config.STATE_FILE) as fh: return json.load(fh)
    except Exception:
        return {}


def save_state(core, contract, last_bar):
    try:
        os.makedirs(config.RUNTIME_DIR, exist_ok=True)
        tmp = f"{config.STATE_FILE}.tmp"
        with open(tmp, "w") as fh:
            json.dump({"day": date.today().isoformat(), "contract": contract, "last_bar": last_bar.isoformat() if last_bar else None,
                       "pend": core.pend, "pos": core.pos}, fh)
        os.replace(tmp, config.STATE_FILE)
    except Exception as e:
        print(f"[WARNING] state save failed: {e}")


def report():
    t = date.today()
    print("[REPORT] " + journal.format_summary(journal.summary(t.isoformat(), t.isoformat()), f"P&L by strategy {t} ({'PAPER' if config.DRY_RUN else 'LIVE'})"))
    print("[REPORT] " + journal.format_summary(journal.summary(t.replace(day=1).isoformat(), t.isoformat()), f"P&L by strategy {t:%B %Y} (month to date)"))


def log_fill(kind, why, sym, side, ref, fill):
    """Paper: ref = the level the rules use, signal = live LTP when we acted, fill = the simulated fill."""
    if fill_log is not None:
        fill_log.record(config.RUNTIME_DIR, config.ALGO_NAME, "PAPER" if config.DRY_RUN else "LIVE", "gold_trend", kind, why,
                        sym, side, config.LOTS * config.MULT, signal_px=feed.last_price(), fill_px=fill, ref_px=ref)


def handle(ev, sym, ts_prev):
    t = ev["type"]; side = {1: "LONG", -1: "SHORT"}.get(ev.get("dir"), "")
    if t == "PENDING":
        print(f"[SIGNAL] {side} setup (RSI {ev['rsi']}, ATR {ev['atr']}) -> entry order {ev['level']:.0f}, R {ev['R']:.0f}")
    elif t == "CANCEL":
        print(f"[CANCEL] pending entry cancelled ({ev['reason']})")
    elif t == "ENTRY":
        log_fill("ENTRY", "BREAKOUT", sym, "BUY" if ev["dir"] == 1 else "SELL", ev["price"], ev["price"])
        print(f"[DRY RUN] [ENTRY] {side} {config.LOTS} lot {sym} @ {ev['price']:.0f} stop {ev['stop']:.0f} (R {ev['R']:.0f})")
    elif t == "LADDER":
        print(f"[LADDER] {ev['k']}R reached -> stop {ev['stop']:.0f}")
    elif t == "EXIT":
        when = (ts_prev if ev.get("at_prev_bar") and ts_prev else datetime.fromisoformat(ev["ts"])).isoformat(timespec="minutes")
        net = journal.record(sym, ev, when)
        log_fill("EXIT", ev["why"], sym, "SELL" if ev["dir"] == 1 else "BUY", ev["price"], ev["price"])
        print(f"[DRY RUN] [EXIT] {side} {sym} {ev['why']} @ {ev['price']:.0f} (entry {ev['entry']:.0f}) net Rs {net:,.0f}")


def main():
    if not config.DRY_RUN:
        print("[STARTUP] GOLD_LIVE=true is not supported yet - this algo is paper-only until live order handling is built. Exiting.")
        return 1
    print(f"[STARTUP] {config.ALGO_NAME} | {config.SYMBOL_NAME} {config.LOTS} lot | window {config.WINDOW_START // 60:02d}:{config.WINDOW_START % 60:02d}-"
          f"{config.WINDOW_END // 60:02d}:{config.WINDOW_END % 60:02d} | DRY_RUN={config.DRY_RUN}")
    monitor.start()
    config.objconn = login()
    while config.objconn is None:
        print("[STARTUP] no broker session - retrying in 10s"); time.sleep(10); config.objconn = login()
    pick = instruments.pick(instruments.gold_futures())
    if pick is None:
        print("[ERROR] no GOLDM future found in the scrip master - exiting"); return 1
    exp, sym, tok = pick
    print(f"[INSTR] trading {sym} (token {tok}, expiry {exp}, roll when <= {config.ROLL_DAYS} days left)")
    feed.start(sym, tok)
    core = GoldTrendCore(ws=config.WINDOW_START, we=config.WINDOW_END, rsi_n=config.RSI_N, atr_n=config.ATR_N, up=config.RSI_UP,
                         dn=config.RSI_DN, rnd=config.ROUND, tick=config.TICK, warmup_bars=config.WARMUP_BARS)
    # ---- warm-up: indicators from history (no trading), then restore today's open position / pending order ----
    core.trading = False
    hist = history(tok, config.HISTORY_DAYS)
    for b in hist: core.on_bar(*b)
    core.trading = True
    last_bar = hist[-1][0] if hist else None
    print(f"[WARMUP] {len(hist)} 1-min bars, {core.nh} hourly candles, RSI {core.rsi if core.rsi is None else round(core.rsi, 1)}, "
          f"ATR {core.atr if core.atr is None else round(core.atr, 1)}" + ("" if core.nh > config.WARMUP_BARS else " - NOT enough history yet: signals start later"))
    st = load_state()
    if st.get("day") == date.today().isoformat() and st.get("contract") == sym:
        core.restore(st.get("pend"), st.get("pos"))
        if core.pos: print(f"[STATE] resumed open position {core.pos}")
        if core.pend: print(f"[STATE] resumed pending {'LONG' if core.pend['dir'] == 1 else 'SHORT'} entry at {core.pend['level']:.0f}, R {core.pend['R']:.0f}")
    ts_prev = last_bar; eow_done = False
    while not config.kill_switch:
        now = datetime.now()
        for b in feed.completed(last_bar, now):
            for ev in core.on_bar(*b): handle(ev, sym, ts_prev)
            ts_prev = last_bar = b[0]
        tod = now.hour * 60 + now.minute
        if not eow_done and tod >= config.WINDOW_END and (core.pos or core.pend):
            for ev in core.force_window_end(now): handle(ev, sym, ts_prev)
            eow_done = True
        lp = feed.last_price()
        mtm = ((lp - core.pos["entry"]) * core.pos["dir"] * config.MULT * config.LOTS) if (core.pos and lp) else 0.0
        today_s = journal.summary(date.today().isoformat(), date.today().isoformat())
        monitor.realised, monitor.trades = today_s["net"], today_s["trades"]
        monitor.day_pnl = mtm                  # Live P&L = open position only; realised -> Day P&L
        save_state(core, sym, last_bar)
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
