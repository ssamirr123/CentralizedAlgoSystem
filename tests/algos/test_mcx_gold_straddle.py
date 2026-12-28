"""Unit tests for trading/algos/MCX_Gold_Straddle (no network, no broker)."""
from __future__ import annotations

import importlib
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

ALGO = Path(__file__).resolve().parents[2] / "trading" / "algos" / "MCX_Gold_Straddle"
_MODS = ("config", "core", "instruments", "journal", "quotes", "monitor", "log_setup", "tools", "pnl")


def _purge():
    for name in list(sys.modules):
        if name.split(".")[0] in _MODS:
            del sys.modules[name]


@pytest.fixture()
def gs(monkeypatch, tmp_path):
    monkeypatch.delenv("GOLD_STRADDLE_LIVE", raising=False)
    _purge(); saved = list(sys.path); sys.path.insert(0, str(ALGO))
    try:
        cfg = importlib.import_module("config")
        monkeypatch.setattr(cfg, "RUNTIME_DIR", tmp_path); monkeypatch.setattr(cfg, "JOURNAL_FILE", tmp_path / "journal.csv")
        monkeypatch.setattr(cfg, "STATE_FILE", tmp_path / "state.json")
        yield cfg
    finally:
        sys.path[:] = saved; _purge()


NOW = datetime(2026, 12, 29, 17, 31, 0)


def q(ltp, bid=None, ask=None, mins_ago=2):
    return dict(ltp=ltp, bid=bid, ask=ask, trade_ts=datetime(2026, 12, 29, 17, 31 - mins_ago, 0) if mins_ago < 31 else datetime(2026, 12, 29, 16, 0), volume=10)


def _chain():
    ch = {}
    for k in (132000, 132100, 132200):
        for o in ("CE", "PE"):
            ch[(k, o)] = dict(strike=k, opt=o, symbol=f"GOLDM05JAN27{k}{o}", token=f"{k}{o}")
    return ch


def test_paper_by_default_and_live_flag(gs, monkeypatch):
    assert gs.DRY_RUN is True and gs.ALGO_NAME == "MCX_Gold_Straddle" and gs.SL_MULT == 1.725
    monkeypatch.setenv("GOLD_STRADDLE_LIVE", "true"); _purge(); cfg = importlib.import_module("config")
    assert cfg.DRY_RUN is False                     # main.py refuses to start in this case


def test_pick_atm_by_parity_and_liquidity(gs):
    core = importlib.import_module("core"); ch = _chain()
    qs = {"132000CE": q(1500), "132000PE": q(1300), "132100CE": q(1440), "132100PE": q(1410), "132200CE": q(1380), "132200PE": q(1395)}
    assert core.pick_atm(ch, qs, NOW, 60) == (132200, "ok")                   # |1380-1395| = 15 is the smallest
    qs["132200PE"] = q(1395, mins_ago=90)                                     # stale -> not liquid
    assert core.pick_atm(ch, qs, NOW, 60) == (132100, "ok")
    assert core.pick_atm(ch, {}, NOW, 60)[0] is None


def test_entry_stop_on_close_and_time_exit_with_both_pnls(gs):
    core = importlib.import_module("core"); journal = importlib.import_module("journal")
    ch = _chain(); rows = [ch[(132100, "CE")], ch[(132100, "PE")]]
    b = core.Book(1.725, 10, 1)
    b.enter(rows, {"132100CE": q(1000, 995, 1005), "132100PE": q(800, 796, 804)}, NOW)
    assert [l["sl"] for l in b.legs] == [1725.0, 1380.0] and b.entered
    assert b.check_stops({"132100CE": q(1724), "132100PE": q(700)}, datetime(2026, 12, 29, 17, 40)) == []
    out = b.check_stops({"132100CE": q(1726, 1720, 1730), "132100PE": q(650)}, datetime(2026, 12, 29, 18, 5))
    assert [l["opt"] for l in out] == ["CE"] and out[0]["exit"] == 1726 and len(b.open_legs()) == 1
    p = journal.record(out[0])
    assert p["gross_ltp"] == pytest.approx((1000 - 1726) * 10)
    assert p["gross_quotes"] == pytest.approx((995 - 1730) * 10) and p["spread_cost"] == pytest.approx(90.0)
    b.mark({"132100PE": q(400)}); assert b.mtm() == pytest.approx((800 - 400) * 10)
    out = b.close_all({"132100PE": q(380, 378, 382)}, datetime(2026, 12, 29, 23, 29, 30))
    assert out[0]["why"] == "TIME_2329" and not b.open_legs()
    journal.record(out[0]); s = journal.summary()
    assert s["trades"] == 2 and s["wins"] == 1 and s["quoted"] == 2


def test_close_all_without_quote_uses_last_price(gs):
    core = importlib.import_module("core"); ch = _chain()
    b = core.Book(1.725, 10, 1); b.enter([ch[(132000, "CE")]], {"132000CE": q(900)}, NOW)
    b.mark({"132000CE": q(850)}); out = b.close_all({}, datetime(2026, 12, 29, 23, 29, 30))
    assert out[0]["exit"] == 850 and out[0]["why"] == "TIME_2329_NOQUOTE"


def test_spread_and_charges(gs):
    core = importlib.import_module("core")
    assert core.spread_pct(dict(bid=99, ask=101)) == pytest.approx(2.0)
    assert core.spread_pct(dict(bid=None, ask=101)) is None
    prem = 1000 * 10; fees = prem * 0.000418 + prem * 1e-6
    assert core.option_charges(1000, "S", 10, 1) == pytest.approx(20 + fees + prem * 0.0005 + 0.18 * (20 + fees))


def test_state_round_trip(gs):
    core = importlib.import_module("core"); ch = _chain()
    b = core.Book(1.725, 10, 1); b.enter([ch[(132000, "CE")], ch[(132000, "PE")]], {"132000CE": q(900), "132000PE": q(910)}, NOW)
    b2 = core.Book(1.725, 10, 1); b2.restore(b.to_dict())
    assert b2.entered and len(b2.open_legs()) == 2 and b2.legs[1]["sl"] == round(910 * 1.725, 2)


def test_instruments_parse_and_nearest_expiry(gs):
    ins = importlib.import_module("instruments")
    rows = [dict(exch_seg="MCX", name="GOLDM", instrumenttype="OPTFUT", symbol="GOLDM05JAN27132000CE", token="1", strike="13200000.000000", expiry="05JAN2027"),
            dict(exch_seg="MCX", name="GOLDM", instrumenttype="OPTFUT", symbol="GOLDM05JAN27132000PE", token="2", strike="13200000.000000", expiry="05JAN2027"),
            dict(exch_seg="MCX", name="GOLDM", instrumenttype="OPTFUT", symbol="GOLDM04FEB27132000CE", token="3", strike="13200000.000000", expiry="04FEB2027"),
            dict(exch_seg="MCX", name="GOLDM", instrumenttype="FUTCOM", symbol="GOLDM05FEB27FUT", token="9", strike="-1", expiry="05FEB2027"),
            dict(exch_seg="NFO", name="NIFTY", instrumenttype="OPTIDX", symbol="X", token="7", strike="1", expiry="05JAN2027")]
    opts = ins.options(rows); assert len(opts) == 3 and opts[0]["strike"] == 132000 and opts[0]["opt"] == "CE"
    assert ins.nearest_expiry(opts, date(2026, 12, 29)) == date(2027, 1, 5)
    assert ins.nearest_expiry(opts, date(2027, 1, 5)) == date(2027, 1, 5)          # expiry day trades the expiring contract
    assert set(ins.chain(opts, date(2027, 1, 5))) == {(132000, "CE"), (132000, "PE")}
    assert ins.underlying_future(ins.futures(rows), date(2027, 1, 5))[1] == "GOLDM05FEB27FUT"


def test_quote_parse(gs):
    qt = importlib.import_module("quotes")
    r = qt.parse({"ltp": 1450.5, "exchTradeTime": "29-Dec-2026 17:30:41", "tradeVolume": 12,
                  "depth": {"buy": [{"price": 1448, "quantity": 100, "orders": 1}], "sell": [{"price": 0, "quantity": 0}, {"price": 1453, "quantity": 100}]}})
    assert r["ltp"] == 1450.5 and r["bid"] == 1448 and r["ask"] == 1453 and r["trade_ts"] == datetime(2026, 12, 29, 17, 30, 41)


# ---------------- CRUDEOIL added (28 Dec 2026) ----------------

def test_crude_configured_and_can_be_switched_off(gs, monkeypatch):
    keys = {i["key"]: i for i in gs.INSTRUMENTS}
    assert keys["crude"]["name"] == "CRUDEOIL" and keys["crude"]["mult"] == 100 and keys["crude"]["step"] == 50
    assert keys["crude"]["strategy"] == "crude_straddle" and gs.TOTAL_LOTS == 4
    monkeypatch.setenv("MCX_STRADDLE_CRUDE_ENABLED", "false")
    cfg = importlib.reload(gs)
    assert [i["key"] for i in cfg.INSTRUMENTS] == ["gold"] and cfg.TOTAL_LOTS == 2


def test_crude_leg_uses_its_own_multiplier_and_strategy(gs):
    journal = importlib.import_module("journal")
    from core import Book
    b = Book(1.725, 100, 1, "crude_straddle")
    rows = [dict(opt="CE", strike=5000, symbol="CRUDEOIL19JAN275000CE", token="1"),
            dict(opt="PE", strike=5000, symbol="CRUDEOIL19JAN275000PE", token="2")]
    b.enter(rows, {"1": q(100.0, 99.5, 100.5), "2": q(90.0, 89.5, 90.5)}, NOW)
    assert all(l["strategy"] == "crude_straddle" and l["mult"] == 100 for l in b.legs)
    for l in b.close_all({"1": q(80.0, 79.5, 80.5), "2": q(70.0, 69.5, 70.5)}, NOW.replace(hour=23, minute=29)):
        journal.record(l)
    s = journal.summary()
    c = s["by"]["crude_straddle"]
    assert c["trades"] == 2 and c["gross"] == pytest.approx(4000)          # (20 + 20) pts x 100
    txt = journal.format_summary(s, "t")
    assert "crude_straddle" in txt and "gold_straddle" in txt and "TOTAL" in txt


def test_daily_open_legs_reads_both_books(tmp_path):
    from trading.weekly_check import daily
    import json
    d = tmp_path / "MCX_Gold_Straddle" / "runtime"; d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"day": "2026-12-29", "books": {
        "gold": {"legs": [{"open": True, "symbol": "GOLDM05JAN27132100CE", "qty": 10, "entry": 900, "sl": 1552.5}]},
        "crude": {"legs": [{"open": True, "strategy": "crude_straddle", "symbol": "CRUDEOIL19JAN275000PE", "qty": 100, "entry": 90, "sl": 155.25},
                           {"open": False, "symbol": "x"}]}}}))
    out = daily.open_legs(tmp_path, "MCX_Gold_Straddle")
    assert any(o.startswith("GSTR gold_straddle: SELL GOLDM") for o in out)
    assert any(o.startswith("GSTR crude_straddle: SELL CRUDEOIL") for o in out) and len(out) == 2
