"""TCC Overview page: POST /api/strategy-pnl (algo monitors / daily job) and GET /api/overview."""
from __future__ import annotations

from datetime import timedelta

import pytest

from trading.api import overview_routes as ov


@pytest.fixture
def ctx(client, auth, seed_server):
    seed_server(name="ec2-1", ec2_instance_id="i-test", status="RUNNING")
    for name in ("NiftyEdgePortfolio", "ETF_Momentum"):
        assert client.post("/api/algos", json={"algo_id": name, "server_id": "ec2-1"}, headers=auth).status_code == 201
    return client


NEP = {"algo_id": "NiftyEdgePortfolio", "server_id": "ec2-1"}
ETF = {"algo_id": "ETF_Momentum", "server_id": "ec2-1"}


def _snap(**kw):
    body = {**NEP, "realised": 9000.0, "open_mtm": -1200.0,
            "strategies": [
                {"name": "st10", "realised": 7084.0, "open_mtm": -1200.0, "open_legs": 1, "trades": 2,
                 "last_entry": "2026-12-31 13:20:00"},
                {"name": "strangle60", "realised": 1916.0, "open_mtm": 0.0, "open_legs": 0, "trades": 2},
                {"name": "ema_rocket", "realised": 0.0, "open_legs": 0, "trades": 0},
            ],
            "risk": {"daily_loss_limit": 25000, "day_pnl": 7800.0, "dd_stop": 170000, "dd_now": -22400.0},
            "health": {"position_check": "OK", "pending_orders": 0, "blocked": False}}
    body.update(kw)
    return body


def test_strategy_pnl_requires_auth(ctx):
    assert ctx.post("/api/strategy-pnl", json=_snap()).status_code == 401


def test_unregistered_algo_is_rejected(ctx, auth):
    r = ctx.post("/api/strategy-pnl", json={**_snap(), "algo_id": "Nope"}, headers=auth)
    assert r.status_code == 404


def test_snapshot_feeds_strategy_table_intraday_risk_and_health(ctx, auth):
    r = ctx.post("/api/strategy-pnl", json=_snap(), headers=auth)
    assert r.status_code == 200 and r.json() == {"success": True, "rows": 3, "snapshot": True}
    assert ctx.post("/api/strategy-pnl", json=_snap(), headers=auth).json()["snapshot"] is False   # <45 s: no 2nd point
    o = ctx.get("/api/overview", headers=auth).json()
    rows = {s["strategy"]: s for s in o["strategies"] if s["algo"] == "NiftyEdgePortfolio"}
    assert set(rows) == {"st10", "strangle60", "ema_rocket"}
    st10 = rows["st10"]
    assert (st10["today"], st10["open_mtm"], st10["open_legs"], st10["mtd"]) == (7084.0, -1200.0, 1, 7084.0)
    assert st10["last_entry"] == "2026-12-31 13:20:00" and st10["expected_month"] == 8781
    assert len(st10["last30"]) == 30 and st10["last30"][-1] == 7084.0
    assert rows["ema_rocket"]["open_mtm"] is None
    nep = next(a for a in o["algos"] if a["algo"] == "NiftyEdgePortfolio")
    assert nep["day_realised"] == 9000.0 and nep["open_legs"] == 1 and nep["strategies"] == 3
    assert nep["risk"]["daily_loss_limit"] == 25000 and nep["health"]["position_check"] == "OK"
    assert len(o["intraday"]) == 1 and o["intraday"][0]["total"] == 7800.0
    assert o["totals"]["day_realised"] == 9000.0


def test_history_mode_keeps_open_figures_and_adds_no_intraday_point(ctx, auth):
    ctx.post("/api/strategy-pnl", json=_snap(), headers=auth)
    r = ctx.post("/api/strategy-pnl", json={**NEP, "history": True,
                                            "strategies": [{"name": "st10", "realised": 7100.0, "trades": 2}]}, headers=auth)
    assert r.json()["snapshot"] is False
    o = ctx.get("/api/overview", headers=auth).json()
    st10 = next(s for s in o["strategies"] if s["strategy"] == "st10")
    assert st10["today"] == 7100.0 and st10["open_mtm"] == -1200.0 and st10["open_legs"] == 1
    assert len(o["intraday"]) == 1


def test_history_backfill_builds_mtd_equity_drawdown_and_month_grid(ctx, auth):
    today = ov.ist_today()
    days = [today - timedelta(days=i) for i in (3, 2, 1)]
    for d, v in zip(days, (5000.0, -8000.0, 2000.0)):
        ctx.post("/api/pnl", json={**NEP, "pnl": v, "trade_count": 2, "pnl_date": d.isoformat()}, headers=auth)
        ctx.post("/api/strategy-pnl", json={**NEP, "pnl_date": d.isoformat(), "history": True,
                                            "strategies": [{"name": "st10", "realised": v, "trades": 2}]}, headers=auth)
    o = ctx.get("/api/overview", headers=auth).json()
    assert o["totals"]["from_peak"] == -6000.0 and o["totals"]["worst_fall"] == -8000.0
    assert [e["cum"] for e in o["equity"]] == [5000.0, -3000.0, -1000.0]
    in_month = sum(v for d, v in zip(days, (5000.0, -8000.0, 2000.0)) if d.month == today.month)
    assert o["totals"]["mtd"] == in_month
    st10 = next(s for s in o["strategies"] if s["strategy"] == "st10")
    assert st10["last30"][-4:-1] == [5000.0, -8000.0, 2000.0] and st10["today"] == 0.0
    assert o["month_grid"][0]["algo"] == "NiftyEdgePortfolio" and len(o["months"]) == 6


def test_algo_without_strategy_breakdown_gets_one_row_from_daily_pnl(ctx, auth):
    today = ov.ist_today()
    ctx.post("/api/pnl", json={**ETF, "pnl": 1500.0, "trade_count": 1, "pnl_date": today.isoformat()}, headers=auth)
    o = ctx.get("/api/overview", headers=auth).json()
    etf = [s for s in o["strategies"] if s["algo"] == "ETF_Momentum"]
    assert len(etf) == 1 and etf[0]["strategy"] is None and etf[0]["today"] == 1500.0
    assert o["totals"]["day_realised"] == 1500.0


def test_overview_needs_view_permission_and_valid_day(ctx, auth):
    assert ctx.get("/api/overview").status_code == 401
    assert ctx.get("/api/overview", params={"day": "31-12-2026"}, headers=auth).status_code == 400
