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
    from trading.common.reporting import report_daily_pnl
except ImportError:
    ControlCenterHeartbeatAgent = None
    report_daily_pnl = None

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
