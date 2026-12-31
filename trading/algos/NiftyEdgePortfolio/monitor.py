"""
Best-effort bridge to the control centre (heartbeat + daily P&L), like the other
AngelOne algos' monitor.py. Every call is wrapped in try/except: monitoring can
never affect trading.
"""
import os
import threading
import time
from datetime import date

import config

try:
    from trading.common.heartbeat import ControlCenterHeartbeatAgent
    from trading.common.reporting import report_daily_pnl, report_strategy_pnl
except ImportError:
    ControlCenterHeartbeatAgent = None
    report_daily_pnl = None
    report_strategy_pnl = None

_NAME = os.environ.get("STRATEGY_NAME")
_SERVER = os.environ.get("SERVER_NAME")
_URL = os.environ.get("API_BASE_URL")
_KEY = os.environ.get("CONTROL_API_KEY")
_agent = None
_ctx = None


def _lots():
    return sum(c["lots"] for c in config.STRATEGIES.values() if c.get("enabled"))


def start():
    global _agent
    if not config.monitoring_enabled or ControlCenterHeartbeatAgent is None:
        return None
    if not (_NAME and _SERVER and _URL and _KEY):
        print("[MONITOR] control-centre heartbeat skipped (STRATEGY_NAME/SERVER_NAME/API_BASE_URL/CONTROL_API_KEY not set)")
        return None
    try:
        _agent = ControlCenterHeartbeatAgent(algo_name=_NAME, server_name=_SERVER, api_base_url=_URL, api_key=_KEY)
        _agent.start()
        threading.Thread(target=_loop, daemon=True).start()
    except Exception as e:
        print(f"[MONITOR] start failed (ignored): {e}")
        _agent = None
    return _agent


def attach(ctx):
    global _ctx
    _ctx = ctx


def _metrics():
    """Heartbeat P&L = the dashboard's Live P&L: UNREALISED P&L of the open positions only (Dec 2026).
    Realised P&L goes to the daily P&L history (_realised / Day P&L column)."""
    pnl = getattr(_ctx, "open_mtm", 0.0) if _ctx else 0.0
    return round(float(pnl or 0.0), 2)


def _realised():
    """(realised P&L after charges, closed legs) for today, from journal.csv. This is what goes into the
    daily P&L history: an overnight leg's open MTM must not be booked on the day it was opened and again
    on the day it is closed."""
    try:
        from state import journal
        today = getattr(_ctx, "today", None) or date.today()
        return round(float(journal.realised_today(today)), 2), int(journal.trades_today(today))
    except Exception as e:
        print(f"[MONITOR] realised P&L read failed (ignored): {e}")
        return None, 0


def _loop():
    while _agent is not None:
        try:
            _agent.update_metrics(status="RUNNING", pnl=_metrics(), trading_mode="PAPER" if config.DRY_RUN else "LIVE", running_lots=_lots())
            _report_day()
        except Exception as e:
            print(f"[MONITOR] report ignored error: {e}")
        time.sleep(60)


def _report_day():
    if not report_daily_pnl:
        return
    pnl, n = _realised()
    if pnl is not None:
        report_daily_pnl(_URL, _KEY, _NAME, _SERVER, pnl=pnl, trade_count=n)
    _report_strategies(pnl)


def strategy_snapshot(ctx, today=None):
    """Per-strategy rows for the TCC Overview: realised today (journal, after charges), open MTM and open
    legs (state x live LTP), trades, last entry. Every enabled strategy appears, traded today or not."""
    import csv
    from state import store
    today = (today or getattr(ctx, "today", None) or date.today()).isoformat()
    rows = {n: {"name": n, "realised": 0.0, "open_mtm": 0.0, "open_legs": 0, "trades": 0, "last_entry": None}
            for n, c in config.STRATEGIES.items() if c.get("enabled")}
    if os.path.exists(config.JOURNAL_FILE):
        with open(config.JOURNAL_FILE) as fh:
            for r in csv.DictReader(fh):
                row = rows.setdefault(r["strategy"], {"name": r["strategy"], "realised": 0.0, "open_mtm": 0.0,
                                                     "open_legs": 0, "trades": 0, "last_entry": None})
                if r["exit_dt"][:10] == today:
                    row["realised"] += float(r["net_rs"] or 0)
                    row["trades"] += 1
                e = (r.get("entry_dt") or "")[:19]
                if e and (row["last_entry"] is None or e > row["last_entry"]):
                    row["last_entry"] = e
    for leg in store.legs(ctx.st):
        row = rows.setdefault(leg.strategy, {"name": leg.strategy, "realised": 0.0, "open_mtm": 0.0,
                                             "open_legs": 0, "trades": 0, "last_entry": None})
        row["open_legs"] += 1
        ltp = config.ltp.get(leg.token)
        if ltp is not None and leg.entry_price is not None:
            row["open_mtm"] += leg.pnl_points(ltp) * leg.qty
        e = (leg.entry_dt or "")[:19]
        if e and (row["last_entry"] is None or e > row["last_entry"]):
            row["last_entry"] = e
    for row in rows.values():
        row["realised"], row["open_mtm"] = round(row["realised"], 2), round(row["open_mtm"], 2)
    return list(rows.values())


def risk_health(ctx):
    """Loss-limit / drawdown use and the restart + position-check status, for the Overview's risk panel."""
    from risk import guard
    own = float(getattr(ctx, "day_pnl", 0.0) or 0.0)
    eq = ctx.st.get("equity", {})
    open_mtm = float(getattr(ctx, "open_mtm", 0.0) or 0.0)
    risk = {"daily_loss_limit": config.DAILY_LOSS_LIMIT, "day_pnl": round(own + guard.peer_day_pnl(ctx), 2),
            "dd_stop": config.PORTFOLIO_DD_STOP,
            "dd_now": round(float(eq.get("cum", 0.0)) + open_mtm - float(eq.get("peak", 0.0)), 2)}
    pc = getattr(ctx, "position_check", None) or {}
    health = {"position_check": pc.get("status"), "position_check_when": pc.get("when"),
              "pending_orders": len(ctx.st.get("pending_orders") or []), "blocked": bool(getattr(ctx, "block_new", False))}
    return risk, health


def _report_strategies(realised):
    if not report_strategy_pnl or _ctx is None:
        return
    try:
        rows = strategy_snapshot(_ctx)
        risk, health = risk_health(_ctx)
        report_strategy_pnl(_URL, _KEY, _NAME, _SERVER, rows, realised=realised, open_mtm=_metrics(),
                            risk=risk, health=health, for_date=getattr(_ctx, "today", None))
    except Exception as e:
        print(f"[MONITOR] strategy P&L report ignored error: {e}")


def stop(status="STOPPED", ctx=None):
    global _agent
    if ctx is not None:
        attach(ctx)
    if _agent is None:
        return
    try:
        _agent.update_metrics(status=status, pnl=_metrics(), trading_mode="PAPER" if config.DRY_RUN else "LIVE", running_lots=_lots())
        _report_day()   # final realised figure for the day (legs closed at 15:15-15:29 included)
        _agent.stop()
    except Exception as e:
        print(f"[MONITOR] stop ignored error: {e}")
    _agent = None
