"""DB access for scan runs and the fundamentals cache. Each function opens and
closes its own session so it is safe to call from the worker thread."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import desc, select

from trading.database.connection import SessionLocal
from trading.stocks_research.models import StockFundamentals, StockScanRun

ACTIVE = ("QUEUED", "RUNNING")
TERMINAL = ("COMPLETED", "FAILED")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:  # SQLite drops tzinfo
        return dt.replace(tzinfo=timezone.utc)
    return dt


def to_dict(row: StockScanRun, include_results: bool = True) -> dict:
    d = {
        "scan_id": row.scan_id, "market": row.market, "trigger": row.trigger, "status": row.status,
        "stage": row.stage, "progress_done": row.progress_done, "progress_total": row.progress_total,
        "params": row.params, "funnel": row.funnel, "error": row.error, "requested_by": row.requested_by,
        "created_at": _aware(row.created_at), "started_at": _aware(row.started_at),
        "completed_at": _aware(row.completed_at),
        "result_count": len(row.results or []),
    }
    if include_results:
        d["results"] = row.results or []
    return d


def create_run(market: str, params: dict, trigger: str, requested_by: str | None) -> dict:
    with SessionLocal() as db:
        row = StockScanRun(scan_id=str(uuid.uuid4()), market=market, params=params, trigger=trigger,
                           status="QUEUED", requested_by=requested_by, created_at=_now())
        db.add(row)
        db.commit()
        db.refresh(row)
        return to_dict(row)


def active_run(market: str) -> dict | None:
    with SessionLocal() as db:
        row = db.execute(select(StockScanRun).where(StockScanRun.market == market, StockScanRun.status.in_(ACTIVE))
                         .order_by(desc(StockScanRun.created_at))).scalars().first()
        return to_dict(row) if row else None


def update_run(scan_id: str, **fields) -> None:
    with SessionLocal() as db:
        row = db.get(StockScanRun, scan_id)
        if row is None:
            return
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()


def get_run(scan_id: str) -> dict | None:
    with SessionLocal() as db:
        row = db.get(StockScanRun, scan_id)
        return to_dict(row) if row else None


def latest_completed(market: str) -> dict | None:
    with SessionLocal() as db:
        row = db.execute(select(StockScanRun).where(StockScanRun.market == market, StockScanRun.status == "COMPLETED")
                         .order_by(desc(StockScanRun.completed_at))).scalars().first()
        return to_dict(row) if row else None


def list_runs(market: str | None, limit: int) -> list[dict]:
    with SessionLocal() as db:
        q = select(StockScanRun).order_by(desc(StockScanRun.created_at)).limit(limit)
        if market:
            q = q.where(StockScanRun.market == market)
        return [to_dict(r, include_results=False) for r in db.execute(q).scalars()]


def scheduled_since(market: str, since_utc: datetime) -> bool:
    with SessionLocal() as db:
        row = db.execute(select(StockScanRun.scan_id).where(
            StockScanRun.market == market, StockScanRun.trigger == "SCHEDULED",
            StockScanRun.created_at >= since_utc)).first()
        return row is not None


def recover_interrupted() -> int:
    with SessionLocal() as db:
        rows = db.execute(select(StockScanRun).where(StockScanRun.status.in_(ACTIVE))).scalars().all()
        for r in rows:
            r.status, r.error, r.completed_at = "FAILED", "INTERRUPTED: backend restarted during the scan", _now()
        db.commit()
        return len(rows)


# --- fundamentals cache -------------------------------------------------------
def cache_get(yahoo_symbol: str, ttl_days: int) -> dict | None:
    with SessionLocal() as db:
        row = db.get(StockFundamentals, yahoo_symbol)
        if row is None:
            return None
        if _aware(row.fetched_at) < _now() - timedelta(days=ttl_days):
            return None
        return {"raw": row.raw, "fetched_at": _aware(row.fetched_at)}


def cache_put(yahoo_symbol: str, market: str, raw: dict, score: float | None) -> None:
    with SessionLocal() as db:
        row = db.get(StockFundamentals, yahoo_symbol)
        if row is None:
            row = StockFundamentals(yahoo_symbol=yahoo_symbol, market=market, raw=raw, score=score, fetched_at=_now())
            db.add(row)
        else:
            row.raw, row.score, row.market, row.fetched_at = raw, score, market, _now()
        db.commit()
