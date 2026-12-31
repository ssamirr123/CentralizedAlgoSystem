"""
Restart safety for NiftyEdgePortfolio (shared by SensexEdgePortfolio): no network, no broker.

1. An entry/exit order whose outcome is unknown after a crash is looked up in the broker
   order book at the next start - never sent a second time.
2. A one-shot broker-vs-algo position check runs at start-up and end of day.
"""
from __future__ import annotations

import importlib
import sys
import time
from pathlib import Path

import pytest

ALGO = Path(__file__).resolve().parents[2] / "trading" / "algos" / "NiftyEdgePortfolio"
_MODS = ("config", "context", "feed", "instruments", "engine", "live_context", "monitor", "connectapi", "log_setup",
         "strategies", "state", "broker", "risk", "replay", "nep_btst_option_buy", "backfill_daily_pnl")


def _purge():
    for name in list(sys.modules):
        if name.split(".")[0] in _MODS:
            del sys.modules[name]


@pytest.fixture()
def nep(monkeypatch, tmp_path):
    monkeypatch.delenv("NEP_LIVE", raising=False)
    monkeypatch.setenv("BOT_DRY_RUN", "false")
    _purge()
    sys.path.insert(0, str(ALGO))
    try:
        config = importlib.import_module("config")
        monkeypatch.setattr(config, "RUNTIME_DIR", tmp_path)
        monkeypatch.setattr(config, "STATE_FILE", tmp_path / "state.json")
        monkeypatch.setattr(config, "JOURNAL_FILE", tmp_path / "journal.csv")
        monkeypatch.setattr(config, "PLACE_BROKER_SL", False)
        lc = importlib.import_module("live_context")
        monkeypatch.setattr(lc, "_market_open_now", lambda: True)
        monkeypatch.setattr(importlib.import_module("instruments"), "lookup", lambda e, k, o: (f"NIFTY{k}{o}", f"T{k}{o}"))
        config.objconn = None
        config.sws = None
        yield config, lc
    finally:
        sys.path.remove(str(ALGO))
        _purge()


def _leg(lc, qty=65, side="SELL"):
    Leg = importlib.import_module("context").Leg
    return Leg(strategy="st10", tag="NEP_ST10", expiry="2027-01-05", strike=25000, opt="CE", qty=qty, side=side,
               meta={"sl_mult": 1.5})


class _Book:
    """Fake Angel connection: an order book and positions, and a counter of orders placed."""
    def __init__(self, book=None, positions=None):
        self.book, self.positions, self.placed = book or [], positions or [], 0

    def orderBook(self):
        return {"data": self.book}

    def position(self):
        return {"data": self.positions}

    def placeOrder(self, p):
        self.placed += 1
        return "NEW1"


def _fill(token, side, qty, avg, tag="NEP_ST10", status="complete"):
    return {"orderid": "X1", "symboltoken": token, "transactiontype": side, "ordertag": tag, "variety": "NORMAL",
            "status": status, "filledshares": str(qty), "averageprice": str(avg),
            "updatetime": time.strftime("%d-%b-%Y %H:%M:%S")}


def _crash_during(monkeypatch, lc, ctx, call):
    """Run `call` with the broker order raising mid-flight, as if the process died while the order was out."""
    class Died(Exception):
        pass

    def boom(*a, **k):
        raise Died()
    monkeypatch.setattr(lc.orders, "execute", boom)
    with pytest.raises(Died):
        call()


def test_entry_intent_is_saved_before_the_order_and_cleared_after(nep):
    config, lc = nep
    store = importlib.import_module("state.store")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    leg = ctx.open_leg(_leg(lc), "TEST")
    assert leg is not None and ctx.st["pending_orders"] == []
    assert store.load()["pending_orders"] == []


def test_paper_restart_drops_unfinished_intent_and_does_not_resend(nep, monkeypatch, capsys):
    config, lc = nep
    store = importlib.import_module("state.store")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    _crash_during(monkeypatch, lc, ctx, lambda: ctx.open_leg(_leg(lc), "TEST"))
    st = store.load()                                       # what the next start reads from disk
    assert len(st["pending_orders"]) == 1 and st["pending_orders"][0]["action"] == "ENTRY"
    ctx2 = lc.LiveContext(st)
    assert ctx2.resolve_pending_orders() is True
    assert store.load()["pending_orders"] == [] and store.legs(ctx2.st) == []
    assert "(paper) dropped unfinished ENTRY SELL NIFTY25000CE" in capsys.readouterr().out


def test_live_restart_restores_a_filled_entry_without_resending(nep, monkeypatch, capsys):
    config, lc = nep
    store = importlib.import_module("state.store")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    _crash_during(monkeypatch, lc, ctx, lambda: ctx.open_leg(_leg(lc), "TEST"))
    monkeypatch.setattr(config, "DRY_RUN", False)
    conn = _Book(book=[_fill("T25000CE", "SELL", 65, 99.5)])
    config.objconn = conn
    ctx2 = lc.LiveContext(store.load())
    assert ctx2.resolve_pending_orders() is True
    legs = store.legs(ctx2.st)
    assert len(legs) == 1 and legs[0].entry_price == 99.5 and legs[0].qty == 65 and legs[0].sl == round(99.5 * 1.5, 2)
    assert conn.placed == 0                                 # nothing sent again
    assert "leg restored (not re-sent)" in capsys.readouterr().out


def test_live_restart_drops_an_entry_that_never_reached_the_broker(nep, monkeypatch):
    config, lc = nep
    store = importlib.import_module("state.store")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    _crash_during(monkeypatch, lc, ctx, lambda: ctx.open_leg(_leg(lc), "TEST"))
    monkeypatch.setattr(config, "DRY_RUN", False)
    config.objconn = _Book(book=[_fill("T25000CE", "SELL", 65, 99.5, tag="OTHER_ALGO")])   # someone else's order
    ctx2 = lc.LiveContext(store.load())
    assert ctx2.resolve_pending_orders() is True
    assert store.legs(ctx2.st) == [] and ctx2.st["pending_orders"] == []


def test_live_restart_closes_a_filled_exit_and_never_sends_a_second_exit(nep, monkeypatch, capsys):
    config, lc = nep
    store = importlib.import_module("state.store")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    leg = ctx.open_leg(_leg(lc), "TEST")
    _crash_during(monkeypatch, lc, ctx, lambda: ctx.close_leg(leg, "SL"))
    monkeypatch.setattr(config, "DRY_RUN", False)
    conn = _Book(book=[_fill("T25000CE", "BUY", 65, 120.0)])
    config.objconn = conn
    ctx2 = lc.LiveContext(store.load())
    assert ctx2.resolve_pending_orders() is True
    assert store.legs(ctx2.st) == []
    closed = [l for l in store.legs(ctx2.st, status=None) if l.id == leg.id][0]
    assert closed.exit_price == 120.0 and closed.exit_reason == "SL_RECOVERED"
    assert conn.placed == 0


def test_unresolved_exit_blocks_a_second_exit_and_new_entries(nep, monkeypatch, capsys):
    config, lc = nep
    store = importlib.import_module("state.store")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    leg = ctx.open_leg(_leg(lc), "TEST")
    _crash_during(monkeypatch, lc, ctx, lambda: ctx.close_leg(leg, "SL"))
    monkeypatch.setattr(config, "DRY_RUN", False)
    conn = _Book(book=[_fill("T25000CE", "BUY", 0, 0, status="open")])   # exit order still working
    config.objconn = conn
    ctx2 = lc.LiveContext(store.load())
    assert ctx2.resolve_pending_orders() is False and ctx2.block_new is True
    open_leg = store.legs(ctx2.st)[0]
    assert ctx2.close_leg(open_leg, "TIME_EXIT") is False   # no second exit while the first is unresolved
    assert conn.placed == 0
    assert "NOT sending another" in capsys.readouterr().out


def test_order_book_unavailable_keeps_intents_and_blocks_entries(nep, monkeypatch):
    config, lc = nep
    store = importlib.import_module("state.store")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    _crash_during(monkeypatch, lc, ctx, lambda: ctx.open_leg(_leg(lc), "TEST"))
    monkeypatch.setattr(config, "DRY_RUN", False)
    config.objconn = None                                   # broker not reachable
    ctx2 = lc.LiveContext(store.load())
    assert ctx2.resolve_pending_orders() is False and ctx2.block_new is True
    assert len(store.load()["pending_orders"]) == 1


def test_position_check_ok_and_mismatch(nep, monkeypatch, capsys):
    config, lc = nep
    store = importlib.import_module("state.store")
    guard = importlib.import_module("risk.guard")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    ctx.open_leg(_leg(lc), "TEST")
    assert guard.position_check(ctx, "start-up") == []      # paper: lists holdings only
    assert "paper - broker not checked; algo holds 1 leg(s)" in capsys.readouterr().out
    monkeypatch.setattr(config, "DRY_RUN", False)
    config.objconn = _Book(positions=[{"symboltoken": "T25000CE", "tradingsymbol": "NIFTY25000CE", "netqty": "-65"}])
    assert guard.position_check(ctx, "end of day") == []
    assert "OK - broker matches the algo" in capsys.readouterr().out
    config.objconn = _Book(positions=[{"symboltoken": "T25000CE", "tradingsymbol": "NIFTY25000CE", "netqty": "-130"}])
    bad = guard.position_check(ctx, "end of day")
    assert bad == ["NIFTY25000CE: broker -130 vs algo -65"]
    assert "[ERROR] [POSITION CHECK] end of day: MISMATCH" in capsys.readouterr().out
    config.objconn = None
    assert guard.position_check(ctx, "end of day") == ["unavailable"]


def test_daily_health_counts_restart_and_mismatch_lines(tmp_path):
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    from trading.weekly_check.check import health
    d = tmp_path / "NiftyEdgePortfolio" / "logs" / "2026-12-30"
    d.mkdir(parents=True)
    (d / "app.log").write_text("[CRITICAL] [RECOVERY] 1 order(s) from before the restart need a manual check\n"
                               "[ERROR] [POSITION CHECK] end of day: MISMATCH (1) - x\n"
                               "[POSITION CHECK] start-up: OK - broker matches the algo (0 leg(s): none)\n")
    h = health(tmp_path, "NiftyEdgePortfolio", ["2026-12-30"])["2026-12-30"]
    assert h["recovery"] == 1 and h["position_mismatch"] == 1


def test_overview_strategy_snapshot_and_risk_health(nep, monkeypatch):
    """monitor.strategy_snapshot: realised today from the journal, open MTM / legs from state x LTP,
    every enabled strategy listed; risk_health: loss-limit / drawdown use + position-check status."""
    config, lc = nep
    store = importlib.import_module("state.store")
    guard = importlib.import_module("risk.guard")
    monitor = importlib.import_module("monitor")
    config.ltp["T25000CE"] = 100.0
    ctx = lc.LiveContext(store.load())
    leg = ctx.open_leg(_leg(lc), "TEST")                       # st10 SELL 65 @ 99.5 (paper)
    closed = ctx.open_leg(_leg(lc), "TEST2")
    config.ltp["T25000CE"] = 90.0
    ctx.close_leg(closed, "SL")                                 # closed today -> journal
    rows = {r["name"]: r for r in monitor.strategy_snapshot(ctx, today=ctx.today)}
    assert set(n for n, c in config.STRATEGIES.items() if c.get("enabled")) <= set(rows)
    st10 = rows["st10"]
    assert st10["open_legs"] == 1 and st10["trades"] == 1 and st10["realised"] > 0
    assert st10["open_mtm"] == round((leg.entry_price - 90.0) * 65, 2) and st10["last_entry"]
    assert rows["strangle60"] == {"name": "strangle60", "realised": 0.0, "open_mtm": 0.0, "open_legs": 0,
                                  "trades": 0, "last_entry": None}
    guard.position_check(ctx, "start-up")
    risk, health = monitor.risk_health(ctx)
    assert risk["daily_loss_limit"] == config.DAILY_LOSS_LIMIT and risk["dd_stop"] == config.PORTFOLIO_DD_STOP
    assert health == {"position_check": "PAPER", "position_check_when": "start-up", "pending_orders": 0, "blocked": False}
