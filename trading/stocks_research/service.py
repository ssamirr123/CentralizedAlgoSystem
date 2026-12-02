"""
Job runner + scheduler for the Stocks Research Engine.

- ``submit_scan`` writes a QUEUED row and hands the work to a single worker
  thread (yfinance is synchronous; one scan at a time keeps us polite with
  Yahoo). A second request for a market that already has an active scan
  gets that scan back instead of starting another.
- ``scheduler_loop`` (asyncio, started from the app lifespan only when
  STOCKS_RESEARCH_SCHEDULE_ENABLED=true) submits the daily NSE scan and the
  optional US-watchlist scan. ``due_markets`` is pure for testing.
- ``recover_interrupted`` marks scans orphaned by a restart as FAILED.
"""
from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from trading.core.config import Settings, load_settings
from trading.stocks_research import repository, scoring
from trading.stocks_research.engine import ScanParams, run_scan
from trading.stocks_research.fetchers import Fetcher, YFinanceFetcher

logger = logging.getLogger("trading.stocks_research.service")
IST = ZoneInfo("Asia/Kolkata")

_executor: ThreadPoolExecutor | None = None
_fetcher_factory = YFinanceFetcher  # tests replace this with a fake


def set_fetcher_factory(factory) -> None:
    global _fetcher_factory
    _fetcher_factory = factory


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="stocks-research")
    return _executor


def submit_scan(params: ScanParams, trigger: str = "MANUAL", requested_by: str | None = None,
                run_inline: bool = False) -> tuple[dict, bool]:
    """Returns (run, created). created=False means an active scan for this
    market was returned instead of starting a new one."""
    existing = repository.active_run(params.market)
    if existing is not None:
        return existing, False
    run = repository.create_run(params.market, params.to_dict(), trigger, requested_by)
    if run_inline:
        execute(run["scan_id"], params)
    else:
        _get_executor().submit(execute, run["scan_id"], params)
    logger.info("stocks_research.submitted scan_id=%s market=%s trigger=%s", run["scan_id"], params.market, trigger)
    return run, True


def execute(scan_id: str, params: ScanParams, fetcher: Fetcher | None = None) -> None:
    settings = load_settings()
    ttl = settings.stocks_research_fundamentals_ttl_days
    fetcher = fetcher or _fetcher_factory()
    now = datetime.now(timezone.utc)
    repository.update_run(scan_id, status="RUNNING", stage="UNIVERSE", started_at=now)

    def progress(stage: str, done: int, total: int) -> None:
        repository.update_run(scan_id, stage=stage, progress_done=done, progress_total=total)

    def cache_put(sym: str, market: str, raw: dict) -> None:
        try:
            score = scoring.score_raw(raw).score
        except Exception:  # noqa: BLE001
            score = None
        repository.cache_put(sym, market, raw, score)

    try:
        outcome = run_scan(params, fetcher, cache_get=lambda s: repository.cache_get(s, ttl),
                           cache_put=cache_put, progress=progress)
        repository.update_run(scan_id, status="COMPLETED", stage="DONE", results=outcome.results,
                              funnel=outcome.funnel, completed_at=datetime.now(timezone.utc))
        logger.info("stocks_research.completed scan_id=%s results=%d", scan_id, len(outcome.results))
    except Exception as exc:  # noqa: BLE001
        logger.exception("stocks_research.failed scan_id=%s", scan_id)
        repository.update_run(scan_id, status="FAILED", error=str(exc)[:500],
                              completed_at=datetime.now(timezone.utc))


_SEARCH_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_SEARCH_TTL_S = 600


def search_symbols(query: str, market: str, limit: int = 10) -> list[dict]:
    """Typeahead lookup by name or ticker, cached for 10 minutes per query."""
    import time as _time

    key = (market, query.strip().lower())
    hit = _SEARCH_CACHE.get(key)
    if hit and _time.monotonic() - hit[0] < _SEARCH_TTL_S:
        return hit[1][:limit]
    out = _fetcher_factory().search(query, market, max(limit, 10))
    if len(_SEARCH_CACHE) > 500:
        _SEARCH_CACHE.clear()
    _SEARCH_CACHE[key] = (_time.monotonic(), out)
    return out[:limit]


def recover_interrupted() -> int:
    n = repository.recover_interrupted()
    if n:
        logger.warning("stocks_research.recovered_interrupted count=%d", n)
    return n


# --- scheduler ----------------------------------------------------------------
def _parse_hhmm(value: str, default: time) -> time:
    try:
        hh, mm = value.split(":")
        return time(int(hh), int(mm))
    except Exception:  # noqa: BLE001
        return default


def us_watchlist(settings: Settings) -> list[str]:
    return [t.strip().upper() for t in settings.stocks_research_us_watchlist.split(",") if t.strip()]


def due_markets(now_ist: datetime, settings: Settings, already_ran: set[str]) -> list[str]:
    """Which scheduled scans should start now. NSE: Mon-Fri after the NSE
    run time. US: Tue-Sat IST (the US Mon-Fri sessions close ~02:30 IST the
    next morning) after the US run time, only when a watchlist is set."""
    out = []
    wd = now_ist.weekday()  # Mon=0
    nse_t = _parse_hhmm(settings.stocks_research_nse_run_time, time(16, 15))
    if wd <= 4 and now_ist.time() >= nse_t and "NSE" not in already_ran:
        out.append("NSE")
    us_t = _parse_hhmm(settings.stocks_research_us_run_time, time(3, 0))
    if us_watchlist(settings) and 1 <= wd <= 5 and now_ist.time() >= us_t and "US" not in already_ran:
        out.append("US")
    return out


def _start_of_ist_day_utc(now_ist: datetime) -> datetime:
    return datetime.combine(now_ist.date(), time(0, 0), tzinfo=IST).astimezone(timezone.utc)


def run_due_scans(now_ist: datetime | None = None) -> list[str]:
    settings = load_settings()
    now_ist = now_ist or datetime.now(IST)
    since = _start_of_ist_day_utc(now_ist)
    ran = {m for m in ("NSE", "US") if repository.scheduled_since(m, since)}
    started = []
    for market in due_markets(now_ist, settings, ran):
        tickers = tuple(us_watchlist(settings)) if market == "US" else ()
        _, created = submit_scan(ScanParams(market=market, tickers=tickers), trigger="SCHEDULED",
                                 requested_by="scheduler")
        if created:
            started.append(market)
    return started


async def scheduler_loop(poll_seconds: int = 60) -> None:
    logger.info("stocks_research.scheduler started")
    while True:
        try:
            await asyncio.to_thread(run_due_scans)
        except Exception:  # noqa: BLE001
            logger.exception("stocks_research.scheduler tick failed")
        await asyncio.sleep(poll_seconds)


def schedule_info(settings: Settings | None = None) -> dict:
    s = settings or load_settings()
    return {
        "enabled": s.stocks_research_schedule_enabled,
        "nse_run_time_ist": s.stocks_research_nse_run_time,
        "us_run_time_ist": s.stocks_research_us_run_time,
        "us_watchlist": us_watchlist(s),
        "fundamentals_ttl_days": s.stocks_research_fundamentals_ttl_days,
    }

