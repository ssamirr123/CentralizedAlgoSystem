"""
TCC Overview page (the default page): one GET that returns everything the page draws, plus the
POST the algos use to report per-strategy P&L, risk and health.

Sources (one per number, the same ones Telegram and the Google Sheet use):
  * Day P&L (booked)   - daily_pnl (each algo's realised after charges, POST /api/pnl)
  * Live P&L (open)    - the latest heartbeat's pnl (open positions only)
  * Per strategy       - strategy_daily_pnl (POST /api/strategy-pnl: algo monitors every minute,
                         daily report job at 15:40 / 23:40)
  * Intraday chart     - algo_pnl_snapshots (realised + open, ~1 per minute per algo, kept 10 days)
  * Risk / health      - the latest snapshot's extra JSON (loss limit, drawdown stop, position check)
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from trading.api.deps import Principal, enforce_rate_limit, get_db, get_principal, require_ingest, require_permission
from trading.api.overview_expected import EXPECTED_MONTHLY
from trading.api.routes import _get_or_create_algo, _resolve_server
from trading.api.security.permissions import Permission
from trading.database import models

router = APIRouter(dependencies=[Depends(get_principal), Depends(enforce_rate_limit)])

IST = ZoneInfo("Asia/Kolkata")
SNAPSHOT_MIN_GAP_S = 45          # at most ~1 intraday point per minute per algo
SNAPSHOT_KEEP_DAYS = 10
HISTORY_DAYS = 400
STALE_S = 180                    # heartbeat older than this: live P&L not shown


def ist_today() -> date:
    return datetime.now(IST).date()


# ---------------------------------------------------------------- ingest
class StrategyRowIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    realised: float = 0.0
    open_mtm: float | None = None
    open_legs: int = Field(default=0, ge=0)
    trades: int = Field(default=0, ge=0)
    last_entry: str | None = Field(default=None, max_length=19)     # "YYYY-MM-DD HH:MM:SS"


class StrategySnapshotIn(BaseModel):
    algo_id: str                      # algo NAME
    server_id: str                    # server NAME
    pnl_date: date | None = None      # default: today in IST
    realised: float | None = None     # algo total; default = sum of the rows
    open_mtm: float | None = None
    strategies: list[StrategyRowIn] = Field(default_factory=list)
    risk: dict[str, Any] | None = None
    health: dict[str, Any] | None = None
    history: bool = False             # True: realised/trades only, no intraday point (daily job, backfill)


class StrategySnapshotAck(BaseModel):
    success: bool
    rows: int
    snapshot: bool


@router.post("/strategy-pnl", response_model=StrategySnapshotAck)
def post_strategy_pnl(
    body: StrategySnapshotIn, db: Session = Depends(get_db),
    principal: Principal = Depends(require_ingest),
) -> StrategySnapshotAck:
    server = _resolve_server(db, body.server_id)
    algo = _get_or_create_algo(db, body.algo_id, server)
    day = body.pnl_date or ist_today()
    existing = {
        r.strategy: r for r in db.query(models.StrategyDailyPnl).filter(
            models.StrategyDailyPnl.algo_id == algo.id, models.StrategyDailyPnl.server_id == server.id,
            models.StrategyDailyPnl.date == day)
    }
    for s in body.strategies:
        row = existing.get(s.name)
        if row is None:
            row = models.StrategyDailyPnl(algo_id=algo.id, server_id=server.id, strategy=s.name, date=day,
                                          realised=0.0, open_legs=0, trades=0)
            db.add(row)
        row.realised, row.trades = s.realised, s.trades
        if not body.history:
            row.open_mtm, row.open_legs = s.open_mtm, s.open_legs
            row.last_entry = s.last_entry or row.last_entry
        elif s.last_entry:
            row.last_entry = s.last_entry
        row.updated_at = datetime.now(timezone.utc)

    snap = False
    if not body.history and day == ist_today():
        now = datetime.now(timezone.utc)
        last = (db.query(func.max(models.AlgoPnlSnapshot.timestamp))
                .filter(models.AlgoPnlSnapshot.algo_id == algo.id).scalar())
        if last is not None and last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if last is None or (now - last).total_seconds() >= SNAPSHOT_MIN_GAP_S:
            realised = body.realised if body.realised is not None else sum(s.realised for s in body.strategies)
            open_mtm = body.open_mtm if body.open_mtm is not None else sum(s.open_mtm or 0.0 for s in body.strategies)
            db.add(models.AlgoPnlSnapshot(algo_id=algo.id, server_id=server.id, timestamp=now, date=day,
                                          realised=float(realised), open_mtm=float(open_mtm),
                                          extra={"risk": body.risk, "health": body.health}))
            db.query(models.AlgoPnlSnapshot).filter(
                models.AlgoPnlSnapshot.timestamp < now - timedelta(days=SNAPSHOT_KEEP_DAYS)).delete(synchronize_session=False)
            snap = True
    db.commit()
    return StrategySnapshotAck(success=True, rows=len(body.strategies), snapshot=snap)


# ---------------------------------------------------------------- overview
def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _drawdown(series: list[tuple[date, float]]) -> tuple[float, float, list[dict]]:
    """(current fall from peak, worst fall, [{date, cum, dd}]) of a daily P&L series."""
    cum = peak = worst = 0.0
    out = []
    for d, v in series:
        cum += v
        peak = max(peak, cum)
        worst = min(worst, cum - peak)
        out.append({"date": d.isoformat(), "cum": round(cum, 2), "dd": round(cum - peak, 2)})
    return (round(out[-1]["dd"], 2) if out else 0.0), round(worst, 2), out


@router.get("/overview")
def get_overview(
    day: str | None = None, db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission(Permission.VIEW)),
) -> dict[str, Any]:
    try:
        today = date.fromisoformat(day) if day else ist_today()
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"day must be YYYY-MM-DD: {exc}") from exc
    now = datetime.now(timezone.utc)
    since = today - timedelta(days=HISTORY_DAYS)
    month0, year0 = today.replace(day=1), today.replace(month=1, day=1)

    # ---- algos + latest heartbeat (same query as GET /api/algos) ----
    latest_hb = (db.query(models.Heartbeat.algo_id, func.max(models.Heartbeat.timestamp).label("ts"))
                 .group_by(models.Heartbeat.algo_id).subquery())
    hb = aliased(models.Heartbeat)
    algos: dict[int, dict] = {}
    for a, ts, pnl in (db.query(models.Algo, latest_hb.c.ts, hb.pnl).select_from(models.Algo)
                       .join(models.Server, models.Algo.server_id == models.Server.id)
                       .outerjoin(latest_hb, latest_hb.c.algo_id == models.Algo.id)
                       .outerjoin(hb, (hb.algo_id == models.Algo.id) & (hb.timestamp == latest_hb.c.ts))
                       .order_by(models.Server.name, models.Algo.name).all()):
        if a.id in algos:
            continue
        ts = _aware(ts)
        stale = ts is None or (now - ts).total_seconds() > STALE_S
        algos[a.id] = dict(algo=a.name, server=a.server.name, status=a.status, enabled=a.enabled,
                           trading_mode=a.trading_mode, running_lots=a.running_lots,
                           last_heartbeat=ts.isoformat() if ts else None, stale=stale,
                           live_open=None if (stale or pnl is None) else round(float(pnl), 2),
                           day_realised=0.0, mtd=0.0, open_legs=0, strategies=0, risk=None, health=None)

    # ---- daily realised per algo ----
    daily_by_algo: dict[int, dict[date, float]] = defaultdict(dict)
    for r in db.query(models.DailyPnl).filter(models.DailyPnl.date >= since, models.DailyPnl.date <= today):
        daily_by_algo[r.algo_id][r.date] = float(r.pnl)

    # ---- per strategy ----
    srows: dict[tuple[int, str], dict[date, models.StrategyDailyPnl]] = defaultdict(dict)
    for r in db.query(models.StrategyDailyPnl).filter(models.StrategyDailyPnl.date >= since,
                                                      models.StrategyDailyPnl.date <= today):
        srows[(r.algo_id, r.strategy)][r.date] = r

    # a day an algo has strategy rows but no daily_pnl row: use the strategy sum
    strat_sum: dict[int, dict[date, float]] = defaultdict(lambda: defaultdict(float))
    for (aid, _s), days in srows.items():
        for d, r in days.items():
            strat_sum[aid][d] += float(r.realised)
    for aid, dd in strat_sum.items():
        for d, v in dd.items():
            daily_by_algo[aid].setdefault(d, v)

    # ---- totals ----
    for aid, a in algos.items():
        dd = daily_by_algo.get(aid, {})
        a["day_realised"] = round(dd.get(today, 0.0), 2)
        a["mtd"] = round(sum(v for d, v in dd.items() if d >= month0), 2)
    total_daily: dict[date, float] = defaultdict(float)
    for aid, dd in daily_by_algo.items():
        if aid in algos:
            for d, v in dd.items():
                total_daily[d] += v
    series = sorted(total_daily.items())
    dd_now, dd_worst, equity = _drawdown(series)
    mtd_days = [v for d, v in series if d >= month0 and v != 0]
    day_realised = round(sum(a["day_realised"] for a in algos.values()), 2)
    live_open = round(sum(a["live_open"] or 0.0 for a in algos.values()), 2)

    # ---- strategy table ----
    strategies = []
    reported = set()
    last30 = [today - timedelta(days=i) for i in range(29, -1, -1)]
    for (aid, name), days in sorted(srows.items(), key=lambda kv: (algos.get(kv[0][0], {}).get("algo", ""), kv[0][1])):
        if aid not in algos:
            continue
        reported.add(aid)
        a = algos[aid]
        t = days.get(today)
        last_entry = max((r.last_entry for r in days.values() if r.last_entry), default=None)
        mtd = sum(float(r.realised) for d, r in days.items() if d >= month0)
        exp = EXPECTED_MONTHLY.get(a["algo"], {}).get(name)
        strategies.append(dict(
            algo=a["algo"], server=a["server"], strategy=name,
            today=round(float(t.realised), 2) if t else 0.0,
            open_mtm=round(float(t.open_mtm), 2) if t and t.open_mtm is not None else None,
            open_legs=t.open_legs if t else 0,
            mtd=round(mtd, 2), ytd=round(sum(float(r.realised) for d, r in days.items() if d >= year0), 2),
            last30=[round(float(days[d].realised), 2) if d in days else 0.0 for d in last30],
            last_entry=last_entry, expected_month=exp,
            expected_to_date=round(exp * today.day / 30.44, 2) if exp is not None else None,
        ))
        a["open_legs"] += t.open_legs if t else 0
        a["strategies"] += 1
    for aid, a in algos.items():            # algos that report no strategy breakdown: one row from daily_pnl
        if aid in reported or not daily_by_algo.get(aid):
            continue
        dd = daily_by_algo[aid]
        strategies.append(dict(algo=a["algo"], server=a["server"], strategy=None, today=a["day_realised"],
                               open_mtm=a["live_open"], open_legs=None, mtd=a["mtd"],
                               ytd=round(sum(v for d, v in dd.items() if d >= year0), 2),
                               last30=[round(dd.get(d, 0.0), 2) for d in last30], last_entry=None,
                               expected_month=None, expected_to_date=None))

    # ---- intraday + latest risk / health ----
    snaps = (db.query(models.AlgoPnlSnapshot).filter(models.AlgoPnlSnapshot.date == today)
             .order_by(models.AlgoPnlSnapshot.timestamp).all())
    cur: dict[int, float] = {}
    by_min: dict[str, float] = {}
    for s in snaps:
        if s.algo_id not in algos:
            continue
        cur[s.algo_id] = float(s.realised) + float(s.open_mtm)
        hhmm = _aware(s.timestamp).astimezone(IST).strftime("%H:%M")
        by_min[hhmm] = round(sum(cur.values()), 2)
        ex = s.extra or {}
        algos[s.algo_id]["risk"] = ex.get("risk")
        algos[s.algo_id]["health"] = ex.get("health")
    intraday = [{"t": k, "total": v} for k, v in sorted(by_min.items())]

    # ---- month grid (last 6 months) + share of MTD ----
    months = []
    m = month0
    for _ in range(6):
        months.insert(0, m.strftime("%Y-%m"))
        m = (m - timedelta(days=1)).replace(day=1)
    grid = []
    for aid, a in algos.items():
        dd = daily_by_algo.get(aid, {})
        vals = {mm: round(sum(v for d, v in dd.items() if d.strftime("%Y-%m") == mm), 2) for mm in months}
        if any(vals.values()):
            grid.append({"algo": a["algo"], "server": a["server"], "months": vals})
    share = [{"algo": a["algo"], "mtd": a["mtd"]} for a in algos.values() if a["mtd"]]

    return {
        "as_of": now.isoformat(), "day": today.isoformat(),
        "mode": sorted({a["trading_mode"] for a in algos.values() if a["trading_mode"]}),
        "totals": {
            "day_realised": day_realised, "live_open": live_open, "day_total": round(day_realised + live_open, 2),
            "mtd": round(sum(v for d, v in series if d >= month0), 2),
            "ytd": round(sum(v for d, v in series if d >= year0), 2),
            "from_peak": dd_now, "worst_fall": dd_worst,
            "win_days_mtd": sum(1 for v in mtd_days if v > 0), "days_mtd": len(mtd_days),
        },
        "algos": list(algos.values()),
        "strategies": strategies,
        "intraday": intraday,
        "equity": equity[-260:],
        "months": months, "month_grid": grid, "share_mtd": share,
    }
