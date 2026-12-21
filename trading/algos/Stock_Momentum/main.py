"""
Entry point: python trading/algos/Stock_Momentum/main.py

Long-running process, run and scheduled like ETF_Momentum (Start/Stop from the
Control Center; the EventBridge schedule starts it 09:00 and stops it 15:27 IST).
Most of the month it only refreshes marks and sends heartbeats. Once the first
trading day of a month has closed, it rebalances the paper portfolio at that
day's close: top 25 NIFTY 500 stocks by momentum (buffer to rank 37), NIFTY 500
200-DMA market filter, 30% GOLDBEES.

PAPER ONLY: no broker is connected and no real order is ever placed. Fills are
simulated at the rebalance day's close (with delivery charges) and kept in
trading/data/Stock_Momentum.portfolio.json, which survives restarts.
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

from trading.algos.Stock_Momentum.config import (
    ALGO_NAME, GOLD_SYMBOL, MARKET_INDEX, StockMomentumConfig, load_strategy_config, load_universe,
)
from trading.algos.Stock_Momentum.portfolio import Portfolio
from trading.algos.Stock_Momentum.strategy import is_first_trading_day_of_month, rebalance
from trading.common.config import TradingConfig, load_config
from trading.common.heartbeat import ControlCenterHeartbeatAgent
from trading.common.log_shipper import LogShipper
from trading.common.logger import attach_shipper, get_logger, log_event
from trading.common.market_calendar import is_trading_day
from trading.common.reporting import report_daily_pnl, report_position, report_trade
from trading.common.utils import (
    GracefulShutdown, clear_stop_flag, get_hostname, get_pid, remove_pid_file, write_pid_file,
)

IST = ZoneInfo("Asia/Kolkata")
MARKET_WINDOW = (dtime(9, 0), dtime(16, 30))


def _at(day: date, t: dtime) -> datetime:
    return datetime.combine(day, t, tzinfo=IST)


class StockMomentumRunner:
    def __init__(self, config: TradingConfig, strat: StockMomentumConfig, server_name: str,
                 logger: logging.Logger, cc_agent: ControlCenterHeartbeatAgent | None,
                 universe: list[tuple[str, str]] | None = None) -> None:
        self._config = config
        self._strat = strat
        self._server = server_name
        self._logger = logger
        self._cc = cc_agent
        self._universe = universe if universe is not None else load_universe()
        self.portfolio = Portfolio.load_or_new(strat.state_file, strat.initial_capital)
        self._next_rebalance_check = datetime.min.replace(tzinfo=IST)
        self._next_price_refresh = datetime.min.replace(tzinfo=IST)

    def _report(self, fn, **kwargs) -> None:
        if self._cc is not None:
            fn(self._config.api_base_url, self._config.control_api_key, self._config.strategy_name,
               self._server, **kwargs)

    def _trades_on(self, day: date) -> int:
        iso = day.isoformat()
        n = sum(1 for t in self.portfolio.closed_trades if t["exit_date"] == iso)
        n += sum(1 for h in self.portfolio.holdings.values() if h.entry_date == iso)
        return n

    def push_metrics(self, status: str = "RUNNING") -> None:
        if self._cc is None:
            return
        p = self.portfolio
        n_stocks = sum(1 for s in p.holdings if s != GOLD_SYMBOL)
        filt = {True: "mkt ON", False: "mkt OFF (cash)", None: "mkt ?"}[p.market_filter_on]
        summary = f"{n_stocks} stocks + gold | value {p.total_value():,.0f} | cash {p.cash:,.0f} | {filt}"
        self._cc.update_metrics(status=status, pnl=round(p.unrealised_total(), 2), position=summary,
                                trading_mode="PAPER", running_lots=n_stocks)

    def on_start(self) -> None:
        p = self.portfolio
        log_event(self._logger, logging.INFO, "PORTFOLIO_LOADED", holdings=sorted(p.holdings),
                  cash=round(p.cash, 2), value=round(p.total_value(), 2), last_rebalance=p.last_rebalance,
                  universe=len(self._universe))
        self.push_metrics()

    def on_tick(self, now: datetime) -> None:
        if self._rebalance_due(now):
            self._try_rebalance(now)
        if now >= self._next_price_refresh:
            self._refresh_prices(now)
        self.push_metrics()

    # ── rebalance (same scheduling as ETF_Momentum) ──────────────────────────
    def _rebalance_due(self, now: datetime) -> bool:
        if now < self._next_rebalance_check:
            return False
        today = now.date()
        last = self.portfolio.last_rebalance
        if last is not None and date.fromisoformat(last).replace(day=1) == today.replace(day=1):
            return False
        if last is None and not self._strat.start_now and today.day > 10:
            return False
        return True

    def _schedule_next_check(self, now: datetime, retry: bool = False) -> None:
        if retry:
            self._next_rebalance_check = now + timedelta(minutes=self._strat.rebalance_retry_minutes)
        elif now.time() < self._strat.close_final_time:
            self._next_rebalance_check = _at(now.date(), self._strat.close_final_time)
        else:
            self._next_rebalance_check = _at(now.date() + timedelta(days=1), self._strat.first_check_time)

    def completed(self, df: pd.DataFrame, now: datetime) -> pd.DataFrame:
        if (not df.empty and df.index[-1] == pd.Timestamp(now.date())
                and now.time() < self._strat.close_final_time):
            return df.iloc[:-1]
        return df

    def _try_rebalance(self, now: datetime) -> None:
        from trading.algos.Stock_Momentum import market_data

        today = now.date()
        symbols = [s for s, _ in self._universe]
        closes, volumes, missing = market_data.fetch_daily(
            symbols + [MARKET_INDEX, GOLD_SYMBOL], today - timedelta(days=self._strat.history_calendar_days), today)
        closes = self.completed(closes, now)
        volumes = volumes.reindex(closes.index) if not volumes.empty else volumes
        if closes.empty or len(missing) > 0.5 * len(symbols):
            log_event(self._logger, logging.WARNING, "WARNING", message="Price data incomplete from yfinance; retrying",
                      missing=len(missing))
            self._schedule_next_check(now, retry=True)
            return

        signal_day = closes.index[-1].date()
        p = self.portfolio
        last = p.last_rebalance
        if last is not None and date.fromisoformat(last).replace(day=1) == signal_day.replace(day=1):
            self._schedule_next_check(now)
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
            log_event(self._logger, logging.INFO, "WAITING_FOR_FIRST_TRADING_DAY", signal_day=signal_day.isoformat())
            self._schedule_next_check(now)
            return
        if MARKET_INDEX in missing or GOLD_SYMBOL in missing:
            log_event(self._logger, logging.WARNING, "WARNING", message="Index or GOLDBEES data missing",
                      missing=[s for s in (MARKET_INDEX, GOLD_SYMBOL) if s in missing])
        if missing:
            log_event(self._logger, logging.INFO, "SYMBOLS_WITHOUT_DATA", count=len(missing), symbols=missing[:50])

        result = rebalance(p, closes, volumes, symbols, dict(self._universe), signal_day)
        p.save(self._strat.state_file)
        self._schedule_next_check(now)

        for o in result.orders:
            order_id = f"PAPER-{signal_day:%Y%m%d}-{o.side}-{o.symbol}"
            if o.side == "SELL":
                log_event(self._logger, logging.INFO, "EXIT", symbol=o.symbol, qty=o.qty, price=o.price,
                          reason=o.reason, rank=o.rank, pnl_inr=round(o.pnl_inr or 0.0, 2), mode="PAPER")
                if o.symbol not in p.holdings:
                    self._report(report_position, symbol=o.symbol, quantity=0, average_price=0.0)
            else:
                log_event(self._logger, logging.INFO, "ENTRY", symbol=o.symbol, qty=o.qty, price=o.price,
                          reason=o.reason, rank=o.rank, score=round(o.score or 0.0, 2), mode="PAPER")
            self._report(report_trade, symbol=o.symbol, side=o.side, quantity=o.qty, price=o.price, order_id=order_id)
        log_event(self._logger, logging.INFO, "REBALANCE_DONE", kind=kind, signal_day=signal_day.isoformat(),
                  market_ok=result.market_ok, eligible=result.eligible_count, top=result.ranked_top,
                  orders=len(result.orders), interest=round(result.interest, 2),
                  value=round(result.value_after, 2), cash=round(p.cash, 2),
                  gold_weight=round(result.gold_weight_after, 3), charges_paid=round(p.charges_paid, 2))
        self._next_price_refresh = now

    # ── marks between rebalances ─────────────────────────────────────────────
    def _refresh_prices(self, now: datetime) -> None:
        in_window = is_trading_day(now.date()) and MARKET_WINDOW[0] <= now.time() <= MARKET_WINDOW[1]
        self._next_price_refresh = now + (timedelta(minutes=self._strat.price_refresh_minutes) if in_window
                                          else timedelta(hours=2))
        p = self.portfolio
        if p.holdings:
            from trading.algos.Stock_Momentum import market_data

            today = now.date()
            closes, _, _ = market_data.fetch_daily(sorted(p.holdings), today - timedelta(days=10), today)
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
                    h.prev_close = h.last_price
            p.save(self._strat.state_file)
        for h in p.holdings.values():
            self._report(report_position, symbol=h.symbol, quantity=h.qty, average_price=h.entry_price,
                         last_price=h.last_price, pnl=round(h.unrealised_pnl, 2))
        self._report(report_daily_pnl, pnl=round(p.realised_on(now.date().isoformat()), 2),
                     trade_count=self._trades_on(now.date()))

    def on_stop(self) -> None:
        self.portfolio.save(self._strat.state_file)


def main() -> int:
    config = load_config()
    strat = load_strategy_config()
    server_name = config.server_name or get_hostname()
    logger = get_logger(component=ALGO_NAME, server=server_name, algo=ALGO_NAME)
    log_event(logger, logging.INFO, "ALGO_STARTED", pid=get_pid(), mode=strat.mode,
              close_final_time=strat.close_final_time.isoformat(), state_file=str(strat.state_file))
    if strat.mode != "paper":
        log_event(logger, logging.ERROR, "ERROR",
                  message=f"STOCK_MOMENTUM_MODE={strat.mode!r} is not supported; only 'paper' is implemented")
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
    runner = StockMomentumRunner(config, strat, server_name, logger, cc_agent)
    exit_code = 0
    try:
        runner.on_start()
        log_event(logger, logging.INFO, "START", mode="PAPER")
        while not shutdown.is_set():
            try:
                runner.on_tick(datetime.now(IST))
            except Exception as exc:  # noqa: BLE001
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
