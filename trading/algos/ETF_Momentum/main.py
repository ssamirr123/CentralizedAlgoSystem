"""
Entry point: python trading/algos/ETF_Momentum/main.py

Long-running process (Start/Stop from the Control Center like any other
algo; the EventBridge schedule starts it 09:00 and stops it 15:27 IST on
weekdays). Most of the month it only refreshes marks and sends heartbeats.
Once the first trading day of a month has closed, it rebalances the paper
portfolio into the top-6 ETFs by momentum at that day's close -- the same
rules and prices as the backtest. ETF_MOMENTUM_RULES picks the approved rule
set: v2 (default; risk layer, research E14) or v1 (original rotation). On the 09:00-15:27
schedule that happens the next morning; on a 24/7 box, the same evening.

PAPER ONLY: no broker is connected and no real order is ever placed.
Fills are simulated at the rebalance day's close and kept in
trading/data/ETF_Momentum.portfolio.json, which survives restarts.
"""
from __future__ import annotations

import logging
import sys
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

if __package__ in {None, ""}:
    project_root = Path(__file__).resolve().parents[3]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

import pandas as pd

from trading.algos.ETF_Momentum.config import (
    ALGO_NAME, RULE_SETS, UNIVERSE, EtfMomentumConfig, load_strategy_config,
)
from trading.algos.ETF_Momentum.portfolio import Portfolio
from trading.common.market_calendar import is_trading_day
from trading.algos.ETF_Momentum.strategy import (
    is_first_trading_day_of_month, pledge_actions, rebalance, rebalance_v2,
)
from trading.common.config import TradingConfig, load_config
from trading.common.heartbeat import ControlCenterHeartbeatAgent
from trading.common.log_shipper import LogShipper
from trading.common.logger import attach_shipper, get_logger, log_event
from trading.common.reporting import report_daily_pnl, report_position, report_trade
from trading.common.utils import (
    GracefulShutdown, clear_stop_flag, get_hostname, get_pid, remove_pid_file, write_pid_file,
)

IST = ZoneInfo("Asia/Kolkata")
MARKET_WINDOW = (dtime(9, 0), dtime(16, 30))   # IST, marks refreshed every N min inside it


def _at(day: date, t: dtime) -> datetime:
    return datetime.combine(day, t, tzinfo=IST)


class EtfMomentumRunner:
    def __init__(self, config: TradingConfig, strat: EtfMomentumConfig, server_name: str,
                 logger: logging.Logger, cc_agent: ControlCenterHeartbeatAgent | None) -> None:
        self._config = config
        self._strat = strat
        self._server = server_name
        self._logger = logger
        self._cc = cc_agent
        self.portfolio = Portfolio.load_or_new(strat.state_file, strat.initial_capital)
        self._next_rebalance_check = datetime.min.replace(tzinfo=IST)
        self._next_price_refresh = datetime.min.replace(tzinfo=IST)

    # ── reporting helpers (never raise; dashboard failures never block trading) ──
    @property
    def _reporting(self) -> bool:
        return self._cc is not None

    def _report(self, fn, **kwargs) -> None:
        if self._reporting:
            fn(self._config.api_base_url, self._config.control_api_key, self._config.strategy_name,
               self._server, **kwargs)

    def _trades_on(self, day: date) -> int:
        iso = day.isoformat()
        exits = sum(1 for t in self.portfolio.closed_trades if t["exit_date"] == iso)
        entries = sum(1 for h in self.portfolio.holdings.values() if h.entry_date == iso)
        entries += sum(1 for t in self.portfolio.closed_trades if t["entry_date"] == iso)
        return exits + entries

    def push_metrics(self, status: str = "RUNNING") -> None:
        if self._cc is None:
            return
        p = self.portfolio
        summary = f"{len(p.holdings)} ETFs | value {p.total_value():,.0f} | cash {p.cash:,.0f}"
        self._cc.update_metrics(status=status, pnl=round(p.unrealised_total(), 2), position=summary,
                                trading_mode="PAPER", running_lots=len(p.holdings))

    # ── main-loop tick ───────────────────────────────────────────────────────
    def on_start(self) -> None:
        p = self.portfolio
        if p.initial_capital != self._strat.initial_capital and self._strat.state_file.exists():
            log_event(self._logger, logging.INFO, "CAPITAL_FROM_LEDGER",
                      ledger=p.initial_capital, env=self._strat.initial_capital)
        log_event(self._logger, logging.INFO, "PORTFOLIO_LOADED", holdings=sorted(p.holdings),
                  cash=round(p.cash, 2), value=round(p.total_value(), 2), last_rebalance=p.last_rebalance)
        self.push_metrics()

    def on_tick(self, now: datetime) -> None:
        if self._rebalance_due(now):
            self._try_rebalance(now)
        if now >= self._next_price_refresh:
            self._refresh_prices(now)
        self.push_metrics()

    # ── rebalance ────────────────────────────────────────────────────────────
    def _rebalance_due(self, now: datetime) -> bool:
        """Cheap pre-check (no download): is a rebalance possibly outstanding?"""
        if now < self._next_rebalance_check:
            return False
        today = now.date()
        last = self.portfolio.last_rebalance
        if last is not None and date.fromisoformat(last).replace(day=1) == today.replace(day=1):
            return False                     # already rebalanced this month
        if last is None and not self._strat.start_now and today.day > 10:
            return False                     # fresh start: wait for next month's first trading day
        return True

    def _schedule_next_check(self, now: datetime, retry: bool = False) -> None:
        """Retry soon on a data failure; otherwise look again once another
        session's close can have become final (today's close, else tomorrow)."""
        if retry:
            self._next_rebalance_check = now + timedelta(minutes=self._strat.rebalance_retry_minutes)
        elif now.time() < self._strat.close_final_time:
            self._next_rebalance_check = _at(now.date(), self._strat.close_final_time)
        else:
            self._next_rebalance_check = _at(now.date() + timedelta(days=1), self._strat.first_check_time)

    def completed_closes(self, closes: pd.DataFrame, now: datetime) -> pd.DataFrame:
        """Drop today's still-forming bar before the close is final."""
        if (not closes.empty and closes.index[-1] == pd.Timestamp(now.date())
                and now.time() < self._strat.close_final_time):
            return closes.iloc[:-1]
        return closes

    def _try_rebalance(self, now: datetime) -> None:
        from trading.algos.ETF_Momentum import market_data

        today = now.date()
        symbols = [s for s, _ in UNIVERSE]
        closes, missing = market_data.fetch_closes(
            symbols, today - timedelta(days=self._strat.history_calendar_days), today)
        closes = self.completed_closes(closes, now)
        if closes.empty:
            log_event(self._logger, logging.WARNING, "WARNING", message="No price data from yfinance; retrying")
            self._schedule_next_check(now, retry=True)
            return

        # The latest completed session is the signal day: decisions and paper
        # fills use its close, exactly as the backtest does, even when this
        # runs the next morning.
        signal_day = closes.index[-1].date()
        p = self.portfolio
        last = p.last_rebalance
        if last is not None and date.fromisoformat(last).replace(day=1) == signal_day.replace(day=1):
            self._schedule_next_check(now)   # this month's first session hasn't closed yet
            return
        if is_first_trading_day_of_month(closes.index, signal_day):
            kind = "SCHEDULED"
        elif last is not None:
            kind = "CATCH_UP"
            log_event(self._logger, logging.WARNING, "WARNING",
                      message="First trading day of the month was missed; rebalancing late",
                      signal_day=signal_day.isoformat(), last_rebalance=last)
        elif self._strat.start_now:
            kind = "START_NOW"
        else:
            log_event(self._logger, logging.INFO, "WAITING_FOR_FIRST_TRADING_DAY",
                      signal_day=signal_day.isoformat())
            self._schedule_next_check(now)
            return

        if missing:
            log_event(self._logger, logging.INFO, "SYMBOLS_WITHOUT_DATA", symbols=missing)

        rebalance_fn = rebalance_v2 if self._strat.rules == "v2" else rebalance
        result = rebalance_fn(p, closes, signal_day)
        p.save(self._strat.state_file)
        self._schedule_next_check(now)

        for o in result.orders:
            order_id = f"PAPER-{signal_day:%Y%m%d}-{o.side}-{o.symbol}"
            if o.side == "SELL":
                event = "SL" if o.reason == "SL" else "EXIT"
                log_event(self._logger, logging.INFO, event, symbol=o.symbol, qty=o.qty, price=o.price,
                          reason=o.reason, pnl_inr=round(o.pnl_inr or 0.0, 2), mode="PAPER")
                if o.symbol not in p.holdings:      # a v2 Trim leaves the rest of the position open
                    self._report(report_position, symbol=o.symbol, quantity=0, average_price=0.0)
            else:
                log_event(self._logger, logging.INFO, "ENTRY", symbol=o.symbol, qty=o.qty, price=o.price,
                          reason=o.reason, score=round(o.score or 0.0, 2), mode="PAPER")
            self._report(report_trade, symbol=o.symbol, side=o.side, quantity=o.qty, price=o.price,
                         order_id=order_id)
        log_event(self._logger, logging.INFO, "REBALANCE_DONE", kind=kind, rules=self._strat.rules,
                  signal_day=signal_day.isoformat(),
                  top=result.top, skipped_below_dma=result.skipped_below_dma,
                  orders=len(result.orders), interest=round(result.interest, 2),
                  value=round(result.value_after, 2), cash=round(p.cash, 2))
        if result.targets is not None:
            log_event(self._logger, logging.INFO, "RISK_LAYER", targets=result.targets,
                      est_vol=result.est_vol, exposure=result.exposure, liquid_park=result.liquid_park)
            if result.orders:
                log_event(self._logger, logging.INFO, "PLEDGE_ACTIONS", **pledge_actions(result.orders))
        self._next_price_refresh = now          # push fresh positions/P&L right away

    # ── marks between rebalances ─────────────────────────────────────────────
    def _refresh_prices(self, now: datetime) -> None:
        in_window = is_trading_day(now.date()) and MARKET_WINDOW[0] <= now.time() <= MARKET_WINDOW[1]
        step = timedelta(minutes=self._strat.price_refresh_minutes) if in_window else timedelta(hours=2)
        self._next_price_refresh = now + step

        p = self.portfolio
        if p.holdings:
            from trading.algos.ETF_Momentum import market_data

            today = now.date()
            closes, _ = market_data.fetch_closes(sorted(p.holdings), today - timedelta(days=10), today)
            for sym, h in p.holdings.items():
                if closes.empty or sym not in closes:
                    continue
                s = closes[sym].dropna()
                if s.empty:
                    continue
                h.last_price = float(s.iloc[-1])
                traded_today = s.index[-1] == pd.Timestamp(today)
                if h.entry_date == today.isoformat():
                    h.prev_close = h.entry_price
                elif traded_today and len(s) > 1:
                    h.prev_close = float(s.iloc[-2])
                else:
                    h.prev_close = h.last_price    # no session today -> day P&L 0
            p.save(self._strat.state_file)

        for h in p.holdings.values():
            self._report(report_position, symbol=h.symbol, quantity=h.qty, average_price=h.entry_price,
                         last_price=h.last_price, pnl=round(h.unrealised_pnl, 2))
        self._report(report_daily_pnl, pnl=round(p.realised_on(now.date().isoformat()), 2), trade_count=self._trades_on(now.date()))

    def on_stop(self) -> None:
        self.portfolio.save(self._strat.state_file)


def main() -> int:
    config = load_config()
    strat = load_strategy_config()
    server_name = config.server_name or get_hostname()
    logger = get_logger(component=ALGO_NAME, server=server_name, algo=ALGO_NAME)

    log_event(logger, logging.INFO, "ALGO_STARTED", pid=get_pid(), mode=strat.mode, rules=strat.rules,
              close_final_time=strat.close_final_time.isoformat(), state_file=str(strat.state_file))
    if strat.rules not in RULE_SETS:
        log_event(logger, logging.ERROR, "ERROR",
                  message=f"ETF_MOMENTUM_RULES={strat.rules!r} is not one of {RULE_SETS}")
        return 1
    if strat.mode != "paper":
        log_event(logger, logging.ERROR, "ERROR",
                  message=f"ETF_MOMENTUM_MODE={strat.mode!r} is not supported; only 'paper' is implemented")
        return 1

    write_pid_file(ALGO_NAME)
    clear_stop_flag(ALGO_NAME)

    shipper: LogShipper | None = None
    cc_agent: ControlCenterHeartbeatAgent | None = None
    if config.control_api_key:
        shipper = LogShipper(algo_name=config.strategy_name, server_name=server_name,
                             api_base_url=config.api_base_url, api_key=config.control_api_key)
        shipper.start()
        attach_shipper(logger, shipper)
        cc_agent = ControlCenterHeartbeatAgent(
            algo_name=config.strategy_name, server_name=server_name, api_base_url=config.api_base_url,
            api_key=config.control_api_key, interval_seconds=config.control_heartbeat_interval_seconds,
        )
        cc_agent.start()
    else:
        log_event(logger, logging.INFO, "CONTROL_CENTER_HEARTBEAT_SKIPPED", reason="CONTROL_API_KEY not set")

    shutdown = GracefulShutdown(algo_name=ALGO_NAME)
    runner = EtfMomentumRunner(config, strat, server_name, logger, cc_agent)
    exit_code = 0
    try:
        runner.on_start()
        log_event(logger, logging.INFO, "START", mode="PAPER")
        while not shutdown.is_set():
            try:
                runner.on_tick(datetime.now(IST))
            except Exception as exc:  # noqa: BLE001
                # One bad tick (e.g. a yfinance hiccup) must not kill a months-long run.
                log_event(logger, logging.ERROR, "TICK_ERROR", error=str(exc))
                if cc_agent is not None:
                    runner.push_metrics(status="ERROR")
            shutdown.wait(strat.loop_interval_seconds)
    except Exception as exc:  # noqa: BLE001
        log_event(logger, logging.CRITICAL, "FATAL_ERROR", error=str(exc))
        exit_code = 1
    finally:
        try:
            runner.on_stop()
        except Exception as exc:  # noqa: BLE001
            log_event(logger, logging.ERROR, "STRATEGY_STOP_ERROR", error=str(exc))
        if cc_agent is not None:
            runner.push_metrics(status="STOPPED")
            cc_agent.stop()
        log_event(logger, logging.INFO, "STOP")
        if shipper:
            shipper.stop()
        remove_pid_file(ALGO_NAME)
        clear_stop_flag(ALGO_NAME)
        log_event(logger, logging.INFO, "ALGO_STOPPED_SAFELY")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
