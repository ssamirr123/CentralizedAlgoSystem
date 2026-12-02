"""
Stocks Research Engine API (mounted under /api):

    GET  /stocks-research/config             defaults, thresholds, schedule
    POST /stocks-research/scans              start a scan (202; returns the run)
    GET  /stocks-research/scans              recent runs (no results), ?market=&limit=
    GET  /stocks-research/scans/latest       latest COMPLETED run for ?market=
    GET  /stocks-research/scans/{scan_id}    one run with results (poll this)
    GET  /stocks-research/search?q=&market=  find stocks by name or ticker (typeahead)

All endpoints need VIEW (a scan only reads public market data; it never
trades). Research output, not investment advice.
"""
from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from trading.api.deps import enforce_rate_limit, require_permission
from trading.api.security.permissions import Permission
from trading.stocks_research import repository, scoring, service
from trading.stocks_research.engine import MARKETS, MAX_CUSTOM_TICKERS, UNIVERSES, ScanParams

router = APIRouter(prefix="/stocks-research", tags=["stocks-research"], dependencies=[Depends(enforce_rate_limit)])
_VIEW = require_permission(Permission.VIEW)
_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-&^]{0,19}$")


class ScanRequest(BaseModel):
    market: str = Field(..., description="NSE (Nifty 500) or US (tickers you list)")
    tickers: list[str] = Field(default_factory=list)
    universe: str = Field("NIFTY500", description="NSE only: NIFTY500 (whole index) or CUSTOM (the tickers given)")
    show_all: bool = Field(False, description="Searched lists: list every stock with pass/fail per rule")
    min_score: float = Field(6.5, ge=0, le=10)
    volume_multiple: float = Field(2.0, gt=0, le=50)
    rsi_min: float = Field(50.0, ge=0, le=100)
    top_n: int = Field(50, ge=1, le=500)

    @field_validator("market")
    @classmethod
    def _market(cls, v: str) -> str:
        v = v.strip().upper()
        if v not in MARKETS:
            raise ValueError(f"market must be one of {', '.join(MARKETS)}")
        return v

    @field_validator("universe")
    @classmethod
    def _universe(cls, v: str) -> str:
        v = v.strip().upper()
        if v not in UNIVERSES:
            raise ValueError(f"universe must be one of {', '.join(UNIVERSES)}")
        return v

    @field_validator("tickers")
    @classmethod
    def _tickers(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for raw in v:
            for t in re.split(r"[,\s]+", raw or ""):
                t = t.strip().upper()
                if not t:
                    continue
                if not _TICKER_RE.match(t):
                    raise ValueError(f"invalid ticker: {t}")
                if t not in out:
                    out.append(t)
        if len(out) > MAX_CUSTOM_TICKERS:
            raise ValueError(f"at most {MAX_CUSTOM_TICKERS} tickers per scan")
        return out


class ScanRunOut(BaseModel):
    scan_id: str
    market: str
    trigger: str
    status: str
    stage: str | None
    progress_done: int
    progress_total: int
    params: dict
    funnel: dict | None
    error: str | None
    requested_by: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    result_count: int
    results: list[dict] | None = None


class SubmitOut(BaseModel):
    created: bool
    run: ScanRunOut


@router.get("/config")
def get_config(principal=Depends(_VIEW)) -> dict:
    return {
        "markets": [
            {"id": "NSE", "label": "India — NSE (Nifty 500 or your search)", "needs_tickers": False,
             "max_tickers": MAX_CUSTOM_TICKERS},
            {"id": "US", "label": "US — stocks you search", "needs_tickers": True, "max_tickers": MAX_CUSTOM_TICKERS},
        ],
        "defaults": {"min_score": 6.5, "volume_multiple": 2.0, "rsi_min": 50.0, "top_n": 50},
        "metric_labels": scoring.METRIC_LABELS,
        "bands": [{"min": cut, "name": name} for cut, name in scoring.BANDS],
        "schedule": service.schedule_info(),
    }


@router.post("/scans", status_code=status.HTTP_202_ACCEPTED, response_model=SubmitOut)
def create_scan(body: ScanRequest, principal=Depends(_VIEW)):
    custom = body.market == "US" or body.universe == "CUSTOM"
    if custom and not body.tickers:
        raise HTTPException(422, f"Add at least one {body.market} stock to scan.")
    params = ScanParams(market=body.market, tickers=tuple(body.tickers) if custom else (),
                        universe="CUSTOM" if custom else "NIFTY500", show_all=body.show_all and custom,
                        min_score=body.min_score,
                        volume_multiple=body.volume_multiple, rsi_min=body.rsi_min, top_n=body.top_n)
    run, created = service.submit_scan(params, trigger="MANUAL",
                                       requested_by=getattr(principal, "username", None))
    payload = SubmitOut(created=created, run=ScanRunOut(**run)).model_dump(mode="json")
    return JSONResponse(payload, status_code=status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK)


@router.get("/scans", response_model=list[ScanRunOut])
def list_scans(market: str | None = Query(None), limit: int = Query(20, ge=1, le=100), principal=Depends(_VIEW)):
    m = market.strip().upper() if market else None
    return [ScanRunOut(**r) for r in repository.list_runs(m, limit)]


@router.get("/scans/latest", response_model=ScanRunOut | None)
def latest_scan(market: str = Query(...), principal=Depends(_VIEW)):
    r = repository.latest_completed(market.strip().upper())
    return ScanRunOut(**r) if r else None


@router.get("/scans/{scan_id}", response_model=ScanRunOut)
def get_scan(scan_id: str, principal=Depends(_VIEW)):
    r = repository.get_run(scan_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Scan not found")
    return ScanRunOut(**r)


@router.get("/search")
def search_symbols(q: str = Query(..., min_length=1, max_length=60), market: str = Query("NSE"),
                   limit: int = Query(10, ge=1, le=25), principal=Depends(_VIEW)) -> list[dict]:
    m = market.strip().upper()
    if m not in MARKETS:
        raise HTTPException(422, f"market must be one of {', '.join(MARKETS)}")
    if len(q.strip()) < 2:
        return []
    return service.search_symbols(q, m, limit)
