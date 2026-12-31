"""
MCX_Gold_Straddle entry point (paper only) - GOLDM and CRUDEOIL evening ATM straddles. Start before 17:30 on MCX trading days (09:00 like the other algos is fine);
it stops after the MCX close.
Flow: login -> GOLDM option chain from the scrip master -> 17:31:00 (= 17:30 candle close) pick ATM by put-call parity and
SELL ATM CE + PE (paper, last traded price; bid/ask recorded) -> each minute check the 72.5% per-leg stops on the closed
minute -> 23:29:30 buy back what is open -> journal (P&L at last price and at quotes) -> report -> exit.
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
from datetime import date, datetime  # noqa: E402

from trading.common.utils import write_pid_file  # noqa: E402

write_pid_file(config.ALGO_NAME)

import instruments  # noqa: E402
import journal  # noqa: E402
import monitor  # noqa: E402
import quotes  # noqa: E402
from core import Book, pick_atm, spread_pct  # noqa: E402

try:
    from trading.common import fill_log  # noqa: E402
except Exception:                                  # best effort
    fill_log = None
try:
    from trading.common.utils import is_stop_requested  # noqa: E402
except Exception:
    def is_stop_requested(_):
        return False

STATUS_EVERY = 30 * 60        # seconds between [STATUS] lines while a leg is open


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


def at(now, hms):
    return (now.hour, now.minute, now.second) >= hms


class Inst:
    """One instrument's evening straddle: option chain, underlying future, today's book."""

    def __init__(self, ins: dict, expiry, chain: dict, fut):
        self.ins, self.key, self.name, self.strategy = ins, ins["key"], ins["name"], ins["strategy"]
        self.expiry, self.chain, self.fut = expiry, chain, fut
        self.book = Book(config.SL_MULT, ins["mult"], ins["lots"], ins["strategy"])
        self.last_min = None
        self.last_status = 0.0


def load_state(insts):
    try:
        with open(config.STATE_FILE) as fh:
            st = json.load(fh)
    except Exception:
        return
    if st.get("day") != date.today().isoformat():
        return
    books = st.get("books") or ({"gold": st["book"]} if st.get("book") else {})     # older gold-only file
    for it in insts:
        b = it.book
        b.restore(books.get(it.key))
        for leg in b.legs:                                                         # legs saved before crude was added
            leg.setdefault("strategy", it.strategy); leg.setdefault("mult", it.ins["mult"]); leg.setdefault("lots", it.ins["lots"])
        if b.open_legs():
            print(f"[STATE] {it.name}: resumed {len(b.open_legs())} open leg(s): " + ", ".join(f"{l['symbol']} @ {l['entry']} SL {l['sl']}" for l in b.open_legs()))
        elif b.entered or b.skip_reason:
            print(f"[STATE] {it.name}: today already done ({'entered' if b.entered else 'skipped: ' + str(b.skip_reason)})")


def save_state(insts):
    try:
        os.makedirs(config.RUNTIME_DIR, exist_ok=True)
        tmp = f"{config.STATE_FILE}.tmp"
        with open(tmp, "w") as fh:
            json.dump({"day": date.today().isoformat(), "books": {it.key: it.book.to_dict() for it in insts}}, fh, default=str)
        os.replace(tmp, config.STATE_FILE)
    except Exception as e:
        print(f"[WARNING] state save failed: {e}")


def log_fill(leg, kind, why, side, px, ref):
    """signal = last traded price (the paper fill), ref = the price we would really get (bid on a sell, ask on a buy)."""
    if fill_log is not None:
        fill_log.record(config.RUNTIME_DIR, config.ALGO_NAME, "PAPER" if config.DRY_RUN else "LIVE", leg.get("strategy", config.STRATEGY),
                        kind, why, leg["symbol"], side, leg["qty"], signal_px=px, fill_px=px, ref_px=ref)


def fmt_q(q):
    sp = spread_pct(q)
    return f"ltp {q.get('ltp')} bid {q.get('bid')} ask {q.get('ask')}" + (f" (spread {sp:.2f}%)" if sp is not None else " (no bid/ask)")


def try_entry(it, now):
    book, ins, tag = it.book, it.ins, f"[{it.name}]"
    fq = quotes.full([it.fut[2]]).get(str(it.fut[2])) or {}
    if not fq.get("ltp"):
        book.skip_reason = f"no {it.name} future price (market closed?)"; print(f"[SKIP] {tag} {book.skip_reason}"); return
    f = fq["ltp"]; c = round(f / ins["step"]) * ins["step"]
    near = {k: v for k, v in it.chain.items() if abs(k[0] - c) <= ins["half_width"] and k[0] % ins["step"] == 0}
    qs = quotes.full([v["token"] for v in near.values()])
    k, why = pick_atm(near, qs, now, config.LIQUIDITY_MIN)
    if k is None:
        book.skip_reason = why; print(f"[SKIP] {tag} future {f:.0f}: {why}"); return
    rows = [near[(k, "CE")], near[(k, "PE")]]
    spreads = [spread_pct(qs[r["token"]]) for r in rows]
    if [x for x in spreads if x is None or x > config.SPREAD_MAX_PCT]:
        print(f"[SPREAD] {tag} {'skipping' if config.SPREAD_FILTER_ACTIVE else 'WOULD SKIP (log-only)'}: spreads "
              + ", ".join("n/a" if x is None else f"{x:.2f}%" for x in spreads) + f" vs max {config.SPREAD_MAX_PCT}%")
        if config.SPREAD_FILTER_ACTIVE:
            book.skip_reason = "spread filter"; return
    book.enter(rows, qs, now)
    for leg, r in zip(book.legs, rows):
        q = qs[r["token"]]
        log_fill(leg, "ENTRY", "ATM_1730", "SELL", leg["entry"], q.get("bid"))
        print(f"[DRY RUN] [ENTRY] SELL {ins['lots']} lot {leg['symbol']} @ {leg['entry']} SL {leg['sl']} | {fmt_q(q)}")
    print(f"[ENTRY] {tag} future {f:.0f}, ATM {k}, credit {sum(l['entry'] for l in book.legs):.1f} pts")


def close_legs(legs, kind):
    for leg in legs:
        p = journal.record(leg)
        log_fill(leg, "EXIT", leg["why"], "BUY", leg["exit"], leg.get("exit_ask"))
        nq = "" if p["net_quotes"] is None else f" | at quotes Rs {p['net_quotes']:,.0f} (spread cost Rs {p['spread_cost']:,.0f})"
        print(f"[DRY RUN] [EXIT] {kind} BUY {leg['symbol']} @ {leg['exit']} (entry {leg['entry']}, bid/ask {leg.get('exit_bid')}/{leg.get('exit_ask')}) "
              f"net Rs {p['net_ltp']:,.0f}{nq}")


def report():
    t = date.today()
    print("[REPORT] " + journal.format_summary(journal.summary(t.isoformat(), t.isoformat()), f"P&L {t} ({'PAPER' if config.DRY_RUN else 'LIVE'})"))
    print("[REPORT] " + journal.format_summary(journal.summary(t.replace(day=1).isoformat(), t.isoformat()), f"P&L {t:%B %Y} (month to date)"))


def step(it, now):
    """One pass of the loop for one instrument: entry window, minute-close stops, 23:29 exit, status line."""
    book = it.book
    if not book.entered and not book.skip_reason:
        if at(now, config.ENTRY_LATEST):
            book.skip_reason = "started after the 17:30 entry window"; print(f"[SKIP] [{it.name}] {book.skip_reason}")
        elif at(now, config.ENTRY_AT):
            try_entry(it, now); it.last_min = now.minute
    if book.open_legs():
        if at(now, config.EXIT_AT):
            q = quotes.full([l["token"] for l in book.open_legs()])
            close_legs(book.close_all(q, now), "TIME_2329")
        elif now.minute != it.last_min and now.second >= 2:          # the previous 1-minute candle has closed
            q = quotes.full([l["token"] for l in book.open_legs()])
            book.mark(q); closed = book.check_stops(q, now)
            if closed:
                close_legs(closed, "SL")
            it.last_min = now.minute
        if book.open_legs() and time.time() - it.last_status >= STATUS_EVERY:
            print(f"[STATUS] [{it.name}] " + ", ".join(f"{l['symbol']} {l.get('last_ltp')} (entry {l['entry']}, SL {l['sl']})" for l in book.open_legs())
                  + f" | open MTM Rs {book.mtm():,.0f}")
            it.last_status = time.time()


def main():
    if not config.DRY_RUN:
        print("[STARTUP] GOLD_STRADDLE_LIVE=true is not supported yet - paper only until live orders are built. Exiting.")
        return 1
    names = " + ".join(f"{i['name']} {i['lots']} lot" for i in config.INSTRUMENTS)
    print(f"[STARTUP] {config.ALGO_NAME} | ATM straddle: {names} | entry 17:30 close, SL {config.SL_MULT}x per leg, "
          f"exit 23:29 | spread filter {'ON' if config.SPREAD_FILTER_ACTIVE else 'log-only'} | DRY_RUN={config.DRY_RUN}")
    monitor.start()
    config.objconn = login()
    while config.objconn is None:
        print("[STARTUP] no broker session - retrying in 10s"); time.sleep(10); config.objconn = login()
    from trading.common.scrip_master import load_scrip_master
    rows = load_scrip_master()
    insts = []
    for ins in config.INSTRUMENTS:
        opts = instruments.options(rows, ins["name"]); futs = instruments.futures(rows, ins["name"])
        exp = instruments.nearest_expiry(opts)
        if exp is None or not futs:
            print(f"[ERROR] no {ins['name']} options/futures in the scrip master - skipping it"); continue
        ch = instruments.chain(opts, exp); fut = instruments.underlying_future(futs, exp)
        print(f"[INSTR] {ins['name']} options expiry {exp} ({len(ch)} contracts), underlying {fut[1]} (token {fut[2]})")
        insts.append(Inst(ins, exp, ch, fut))
    if not insts:
        print("[ERROR] nothing to trade - exiting"); monitor.stop("STOPPED"); return 1
    load_state(insts)
    while not config.kill_switch:
        now = datetime.now()
        for it in insts:
            step(it, now)
        save_state(insts)
        s = journal.summary(date.today().isoformat(), date.today().isoformat())
        monitor.realised, monitor.trades = s["net"], s["trades"]
        monitor.day_pnl = sum(it.book.mtm() for it in insts)
        monitor.set_strategies(s.get("by", {}), {it.strategy: it.book.mtm() for it in insts},
                               {it.strategy: len(it.book.open_legs()) for it in insts})
        if (now.hour, now.minute) >= config.SESSION_END:
            print("[STARTUP] STRATEGY STOPPED - after the MCX close, stopping for the day"); report(); break
        if is_stop_requested(config.ALGO_NAME):
            print("[STARTUP] STRATEGY STOPPED - stop requested by the control centre"); report(); break
        time.sleep(1)
    save_state(insts); monitor.stop("STOPPED")
    print("[STARTUP] SHUTTING DOWN")
    return 0


if __name__ == "__main__":
    sys.exit(main())
