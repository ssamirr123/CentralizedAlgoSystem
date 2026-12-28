"""Best-effort control-centre bridge (heartbeat + day P&L), like NEP's monitor. Never affects trading."""
import os
import threading
import time

import config

try:
    from trading.common.heartbeat import ControlCenterHeartbeatAgent
    from trading.common.reporting import report_daily_pnl
except ImportError:
    ControlCenterHeartbeatAgent = None
    report_daily_pnl = None

_NAME = os.environ.get("STRATEGY_NAME") or config.ALGO_NAME
_SERVER = os.environ.get("SERVER_NAME")
_URL = os.environ.get("API_BASE_URL")
_KEY = os.environ.get("CONTROL_API_KEY")
_agent = None
day_pnl = 0.0          # live: open position's unrealised P&L (heartbeat / dashboard Live P&L)
realised = 0.0         # realised today after charges (daily P&L history)
trades = 0


def start():
    global _agent
    if not config.monitoring_enabled or ControlCenterHeartbeatAgent is None or not (_SERVER and _URL and _KEY):
        print("[MONITOR] control-centre heartbeat skipped (SERVER_NAME/API_BASE_URL/CONTROL_API_KEY not set)")
        return None
    try:
        _agent = ControlCenterHeartbeatAgent(algo_name=_NAME, server_name=_SERVER, api_base_url=_URL, api_key=_KEY)
        _agent.start(); threading.Thread(target=_loop, daemon=True).start()
    except Exception as e:
        print(f"[MONITOR] start failed (ignored): {e}"); _agent = None
    return _agent


def _loop():
    while _agent is not None:
        try:
            _agent.update_metrics(status="RUNNING", pnl=round(day_pnl, 2), trading_mode="PAPER" if config.DRY_RUN else "LIVE", running_lots=getattr(config, "TOTAL_LOTS", config.LOTS))
            if report_daily_pnl: report_daily_pnl(_URL, _KEY, _NAME, _SERVER, pnl=round(realised, 2), trade_count=trades)
        except Exception as e:
            print(f"[MONITOR] report ignored error: {e}")
        time.sleep(60)


def stop(status="STOPPED"):
    global _agent
    if _agent is None: return
    try:
        _agent.update_metrics(status=status, pnl=round(day_pnl, 2), trading_mode="PAPER" if config.DRY_RUN else "LIVE", running_lots=getattr(config, "TOTAL_LOTS", config.LOTS))
        if report_daily_pnl: report_daily_pnl(_URL, _KEY, _NAME, _SERVER, pnl=round(realised, 2), trade_count=trades)
        _agent.stop()
    except Exception as e:
        print(f"[MONITOR] stop ignored error: {e}")
    _agent = None
