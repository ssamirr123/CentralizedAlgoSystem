"""
Stocks Research Engine tables, on the canonical Base (one Alembic history).

stock_scan_runs     -- one row per scan (manual or scheduled). The DB is the
                       single source of truth for job state; results and the
                       filter funnel are stored as JSON on the row (always read
                       whole, never queried by field).
stock_fundamentals  -- cache of yfinance fundamentals per Yahoo symbol, reused
                       for STOCKS_RESEARCH_FUNDAMENTALS_TTL_DAYS.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from trading.database.connection import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class StockScanRun(Base):
    __tablename__ = "stock_scan_runs"

    scan_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    market: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="MANUAL")  # MANUAL | SCHEDULED
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="QUEUED", index=True)
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    progress_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    params: Mapped[dict] = mapped_column(JSON, nullable=False)
    funnel: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    results: Mapped[list | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StockFundamentals(Base):
    __tablename__ = "stock_fundamentals"

    yahoo_symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    market: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    raw: Mapped[dict] = mapped_column(JSON, nullable=False)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
