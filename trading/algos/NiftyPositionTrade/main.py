"""
NiftyPositionTrade entry point (paper only). Started by the 09:00 schedule on NSE trading days.
Flow: login -> NIFTY option contracts -> daily NIFTY candles (~3 years) -> restore the open condor from
runtime/state.json -> heartbeat with the condor's MTM -> at 15:20 one decision on the last price with
core.PositionCore (exit / enter) -> P&L report -> stop for the day.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))

import config  # noqa: E402
import log_setup  # noqa: E402

log_setup.init()

import json  # noqa: E402
import time  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402

from trading.common.utils import write_pid_file  # noqa: E402

write_pid_file(config.ALGO_NAME)

import instruments  # noqa: E402
try:
    from trading.common import fill_log  # noqa: E402
except Exception:                                  # best effort
    fill_log = None
try:
    from trading.common.angel_rate_limit import wait as _angel_wait
except Exception:            # pacing is best effort
    def _angel_wait(kind):
        return 0.0
import journal  # noqa: E402
import monitor  # noqa: E402
from core import CALL, PositionCore  # noqa: E402

try:
    from trading.common.utils import is_stop_requested  # noqa: E402
except Exception:
    def is_stop_requested(_):
        return False
try:
    from trading.common.market_calendar import is_trading_day  # noqa: E402
except Exception:
    def is_trading_day(d=None):
        return (d or date.today()).weekday() < 5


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


def next_trading_day(d: date) -> date:
    x = d + timedelta(days=1)
    for _ in range(15):
        if is_trading_day(x):
            return x
        x += timedelta(days=1)
    return x


def daily_candles():
    """[(date, o, h, l, c)] of NIFTY 50 for the last HISTORY_DAYS calendar days (one call: Angel allows 2000 days)."""
    end = datetime.now(); start = end - timedelta(days=config.HISTORY_DAYS)
    for attempt in range(1, 4):
        try:
            _angel_wait("history")
            r = config.objconn.getCandleData({"exchange": config.INDEX_EXCH, "symboltoken": config.INDEX_TOKEN, "interval": "ONE_DAY",
                                              "fromdate": start.strftime("%Y-%m-%d 09:15"), "todate": end.strftime("%Y-%m-%d %H:%M")})
            rows = (r or {}).get("data") or []
            return [(date.fromisoformat(str(x[0])[:10]), float(x[1]), float(x[2]), float(x[3]), float(x[4])) for x in rows]
        except Exception as e:
            print(f"[API RETRY] getCandleData {attempt}/3: {e}"); time.sleep(3 * attempt)
    return []


def spot_quote():
    """dict(ltp, open, high, low) of NIFTY 50, or None."""
    for attempt in range(1, 4):
        try:
            _angel_wait("quote")
            d = config.objconn.ltpData(config.INDEX_EXCH, "Nifty 50", config.INDEX_TOKEN)["data"]
            return {k: float(d[k]) for k in ("ltp", "open", "high", "low") if d.get(k) is not None}
        except Exception as e:
            print(f"[API RETRY] spot quote {attempt}/3: {e}"); time.sleep(2 * attempt)
    return None


def prices(expiry: str, keys):
    """{(strike, opt): ltp} for the requested legs (missing legs are left out)."""
    tok = {}
    for s, o in keys:
        hit = instruments.lookup(expiry, s, o)
        if hit: tok[hit[1]] = (int(s), o)
    out = {}
    for attempt in range(1, 3):
        try:
            _angel_wait("quote")
            r = config.objconn.getMarketData("LTP", {config.OPT_EXCH: list(tok)})
            for q in (r or {}).get("data", {}).get("fetched", []) or []:
                t = str(q.get("symbolToken"))
                if t in tok and q.get("ltp") is not None and float(q["ltp"]) > 0:
                    out[tok[t]] = float(q["ltp"])
            break
        except Exception as e:
            print(f"[API RETRY] option quotes {attempt}/2: {e}"); time.sleep(2)
    return out


def today_bars(candles, q):
    """History + today's bar whose close is the current last price."""
    t = date.today(); bars = [b for b in candles if b[0] < t]
    old = next((b for b in candles if b[0] == t), None)
    o = (old[1] if old else q.get("open", q["ltp"]))
    h = max(old[2] if old else q.get("high", q["ltp"]), q["ltp"]); l = min(old[3] if old else q.get("low", q["ltp"]), q["ltp"])
    return bars + [(t, o, h, l, q["ltp"])]


def load_state(core):
    try:
        with open(config.STATE_FILE) as fh:
            core.load(json.load(fh).get("core", {})); return True
    except FileNotFoundError:
        return False
    except Exception as e:
        print(f"[WARNING] state load failed: {e}"); return False


def save_state(core):
    try:
        os.makedirs(config.RUNTIME_DIR, exist_ok=True)
        tmp = f"{config.STATE_FILE}.tmp"
        with open(tmp, "w") as fh:
            json.dump({"saved": datetime.now().isoformat(timespec="seconds"), "core": core.to_dict()}, fh, indent=1)
        os.replace(tmp, config.STATE_FILE)
    except Exception as e:
        print(f"[WARNING] state save failed: {e}")


def legs_txt(legs):
    return " / ".join(f"{'B' if sd == 1 else 'S'} {s}{o} {px:.2f}" for s, o, sd, px, *_ in legs)


def mtm(core):
    p = core.pos
    if not p: return 0.0
    px = prices(p["expiry"], [(s, o) for s, o, *_ in p["legs"]])
    if len(px) < 4: return 0.0
    return sum(sd * (px[(int(s), o)] - ep) for s, o, sd, ep in p["legs"]) * config.LOT_SIZE * config.LOTS


def report():
    t = date.today()
    print("[REPORT] " + journal.format_summary(journal.summary(t.isoformat(), t.isoformat()), f"P&L by strategy {t} ({'PAPER' if config.DRY_RUN else 'LIVE'})"))
    print("[REPORT] " + journal.format_summary(journal.summary(t.replace(day=1).isoformat(), t.isoformat()), f"P&L by strategy {t:%B %Y} (month to date)"))


def log_fill(kind, why, strike, opt, side, ltp, fill, ts):
    if fill_log is not None:
        fill_log.record(config.RUNTIME_DIR, config.ALGO_NAME, "PAPER" if config.DRY_RUN else "LIVE", "npt_condor", kind, why,
                        f"NIFTY {strike}{opt}", side, config.LOT_SIZE * config.LOTS, signal_px=ltp, fill_px=fill, ref_px=ltp,
                        ts=ts.replace("T", " "))


def handle(ev, now_iso):
    t = ev["type"]
    if t == "ENTRY":
        p = ev["pos"]
        for leg in p["legs"]:                                   # paper fills with the backtest's slippage
            ltp = leg[3]
            leg[3] = round(journal.fill(leg[3], "B" if leg[2] == 1 else "S"), 2)
            log_fill("ENTRY", p.get("why", ""), leg[0], leg[1], "BUY" if leg[2] == 1 else "SELL", ltp, leg[3], now_iso)
        side = "CALL" if p["dir"] == CALL else "PUT"
        print(f"[DRY RUN] [ENTRY] {side} condor {config.LOTS} lot exp {p['expiry']} K {p['k']} | {legs_txt(p['legs'])} | "
              f"debit {p['debit']:.2f} target +{p['target']:.2f} pts | spot {p['entry_spot']:.0f} | {p['why']}")
    elif t == "EXIT":
        p = ev["pos"]
        fills = {k: journal.fill(v, "S" if any(int(s) == k[0] and o == k[1] and sd == 1 for s, o, sd, *_ in p["legs"]) else "B")
                 for k, v in ev["prices"].items()}
        net = journal.record(p, fills, now_iso, ev["why"])
        for (k, o), fx in fills.items():
            buy_leg = any(int(s) == k and o2 == o and sd == 1 for s, o2, sd, *_ in p["legs"])
            log_fill("EXIT", ev["why"], k, o, "SELL" if buy_leg else "BUY", ev["prices"][(k, o)], fx, now_iso)
        print(f"[DRY RUN] [EXIT] {'CALL' if p['dir'] == CALL else 'PUT'} condor exp {p['expiry']} K {p['k']} - {ev['why']} | "
              f"value {ev['value']:.2f} vs debit {p['debit']:.2f} | net Rs {net:,.0f}")
    elif t == "WAIT_PRICES":
        print(f"[SIGNAL] {'CALL' if ev['dir'] == CALL else 'PUT'} condor armed (exp {ev['expiry']} K {ev['k']}) - a leg has no price, retry tomorrow")
    else:
        print(f"[{t}] {ev.get('msg', '')}")


def decide(core):
    q = spot_quote()
    if not q or not q.get("ltp"):
        print("[ERROR] no NIFTY quote - no decision today"); return
    candles = daily_candles()
    if len(candles) < 300:
        print(f"[ERROR] only {len(candles)} daily candles - no decision today"); return
    today = date.today()
    bars = today_bars(candles, q)
    evs = core.step(today, bars, q["ltp"], prices, instruments.EXPIRIES, next_trading_day(today))
    from core import colours, week_key
    W, Wy, D, Dy = colours(bars, week_key(next_trading_day(today)) != week_key(today))
    print(f"[DECISION] spot {q['ltp']:.2f} | weekly {'GREEN' if W == 1 else 'RED'} | daily {'GREEN' if D == 1 else 'RED'} | "
          f"open condor: {'yes' if core.pos else 'no'} | armed: {core.arm} | waiting: {core.wait} | after event: {core.post_event}")
    for ev in evs:
        handle(ev, datetime.now().isoformat(timespec="minutes"))
    if not evs:
        print("[DECISION] nothing to do today")
    save_state(core)


def main():
    if not config.DRY_RUN:
        print("[STARTUP] NPT_LIVE=true is not supported yet - this algo is paper-only until live order handling is built. Exiting.")
        return 1
    if not is_trading_day(date.today()):
        print(f"[STARTUP] {date.today()} is not an NSE trading day - nothing to do."); return 0
    print(f"[STARTUP] {config.ALGO_NAME} | NIFTY quarterly condor {config.LOTS} lot | width {config.WIDTH} | min DTE {config.MIN_DTE} | "
          f"decision {config.DECISION_TIME[0]:02d}:{config.DECISION_TIME[1]:02d} | DRY_RUN={config.DRY_RUN}")
    core = PositionCore(width=config.WIDTH, min_dte=config.MIN_DTE, target_frac=config.TARGET_FRAC, budget_extra=config.BUDGET_EXTRA)
    if load_state(core):
        print(f"[STATE] restored: open condor {json.dumps(core.pos) if core.pos else 'none'} | armed {core.arm} | waiting {core.wait} | "
              f"after event {core.post_event} | last decision {core.last_day}")
    else:
        print("[STATE] first start: no position; waiting for a fresh trigger (daily pullback, weekly flip or post-Budget/expiry)")
    monitor.lots = config.LOTS if core.pos else 0
    monitor.start()
    config.objconn = login()
    while config.objconn is None:
        print("[STARTUP] no broker session - retrying in 10s"); time.sleep(10); config.objconn = login()
    n = instruments.load()
    print(f"[INSTR] {n} NIFTY options; quarterly expiries {[e.isoformat() for e in instruments.EXPIRIES if e.month in (3, 6, 9, 12)][:6]}")
    last_mtm = 0.0
    while not config.kill_switch:
        now = datetime.now()
        if (now.hour, now.minute) >= config.DECISION_TIME and core.last_day != date.today().isoformat():
            decide(core)
            monitor.lots = config.LOTS if core.pos else 0
        if core.pos and time.time() - last_mtm > 900:
            m = mtm(core); last_mtm = time.time()
            s = journal.summary(date.today().isoformat(), date.today().isoformat())
            monitor.realised, monitor.trades, monitor.day_pnl = s["net"], s["trades"], m
            print(f"[MTM] open condor {m:+,.0f} Rs")
        elif not core.pos:
            s = journal.summary(date.today().isoformat(), date.today().isoformat())
            monitor.realised, monitor.trades, monitor.day_pnl = s["net"], s["trades"], 0.0
        if core.last_day == date.today().isoformat() or (now.hour, now.minute) >= config.SESSION_END:
            print("[STARTUP] STRATEGY STOPPED - today's decision is done"); report(); break
        if is_stop_requested(config.ALGO_NAME):
            print("[STARTUP] STRATEGY STOPPED - stop requested by the control centre"); save_state(core); report(); break
        time.sleep(15)
    monitor.stop("STOPPED")
    print("[STARTUP] SHUTTING DOWN")
    return 0


if __name__ == "__main__":
    sys.exit(main())
