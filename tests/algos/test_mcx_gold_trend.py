"""
Unit tests for trading/algos/MCX_Gold_Trend (no network, no broker). The replay-match test runs only when the
research data folder is present (it is on Samir's Mac, not in CI).
"""
from __future__ import annotations

import importlib
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

GOLD = Path(__file__).resolve().parents[2] / "trading" / "algos" / "MCX_Gold_Trend"
_MODS = ("config", "core", "instruments", "journal", "feed", "monitor", "log_setup", "tools")


def _purge():
    for name in list(sys.modules):
        if name.split(".")[0] in _MODS:
            del sys.modules[name]


@pytest.fixture()
def gold(monkeypatch, tmp_path):
    monkeypatch.delenv("GOLD_LIVE", raising=False)
    _purge(); saved = list(sys.path); sys.path.insert(0, str(GOLD))
    try:
        cfg = importlib.import_module("config")
        monkeypatch.setattr(cfg, "RUNTIME_DIR", tmp_path); monkeypatch.setattr(cfg, "JOURNAL_FILE", tmp_path / "journal.csv")
        yield cfg
    finally:
        sys.path[:] = saved; _purge()


def _core(**kw):
    return importlib.import_module("core").GoldTrendCore(**kw)


def _feed(core, start, closes, spread=5.0):
    """One 1-minute bar per minute with the given closes; returns all events."""
    ev, ts = [], start
    for c in closes:
        ev += core.on_bar(ts, c, c + spread, c - spread, c); ts += timedelta(minutes=1)
    return ev, ts


def test_paper_by_default_and_live_flag(gold, monkeypatch):
    assert gold.DRY_RUN is True and gold.ALGO_NAME == "MCX_Gold_Trend"
    monkeypatch.setenv("GOLD_LIVE", "true"); _purge(); cfg = importlib.import_module("config")
    assert cfg.DRY_RUN is False                    # main.py refuses to start in this case


def test_rsi_atr_match_pandas_wilder(gold):
    core = _core(warmup_bars=0)
    rng = np.random.default_rng(1); start = datetime(2026, 1, 5, 9, 0)
    hO, hH, hL, hC = [], [], [], []
    px = 100000.0; ts = start
    for h in range(60):
        o = px; hi = lo = px
        for m in range(60):
            px += rng.normal(0, 20); hi = max(hi, px + 3); lo = min(lo, px - 3)
            core.on_bar(ts, px, px + 3, px - 3, px); ts += timedelta(minutes=1)
        hO.append(o); hH.append(hi); hL.append(lo); hC.append(px)
    hC = np.array(hC); hH = np.array(hH); hL = np.array(hL)
    d = np.diff(hC, prepend=hC[0]); up = np.clip(d, 0, None); dn = np.clip(-d, 0, None)
    ru = pd.Series(up).ewm(alpha=1 / 14, adjust=False).mean().values; rd = pd.Series(dn).ewm(alpha=1 / 14, adjust=False).mean().values
    rsi = 100 - 100 / (1 + ru / np.where(rd == 0, 1e-12, rd))
    pc = np.r_[hC[0], hC[:-1]]; tr = np.maximum(hH - hL, np.maximum(abs(hH - pc), abs(hL - pc)))
    atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().values
    assert core.nh == 60 and core.rsi == pytest.approx(rsi[-1], rel=1e-9) and core.atr == pytest.approx(atr[-1], rel=1e-9)


def test_long_signal_entry_ladder_and_trailing_stop(gold):
    core = _core(warmup_bars=0)
    start = datetime(2026, 1, 5, 9, 0)
    ev, ts = _feed(core, start, [100000 - 5 * i for i in range(300)])          # 5 hours falling -> RSI low
    ev, ts = _feed(core, ts, [98500 + 15 * i for i in range(120)])             # rally -> RSI crosses 60 at an hour close
    pend = [e for e in ev if e["type"] == "PENDING"]
    assert pend and pend[0]["dir"] == 1 and pend[0]["level"] % 10 == 0 and pend[0]["R"] % 10 == 0
    ev2, ts = _feed(core, ts, [100300 + 15 * i for i in range(400)])
    types = [e["type"] for e in ev + ev2]
    assert "ENTRY" in types and "LADDER" in types
    ent = next(e for e in ev + ev2 if e["type"] == "ENTRY")
    assert ent["stop"] == ent["price"] - ent["R"]
    lad = [e for e in ev2 if e["type"] == "LADDER"][-1]
    assert lad["stop"] == ent["price"] + (lad["k"] - 1) * ent["R"]
    ev3, ts = _feed(core, ts, [core.pos["stop"] - 50] if core.pos else [])      # fall through the trailed stop
    ex = [e for e in ev3 if e["type"] == "EXIT"]
    assert ex and ex[0]["why"].startswith("TRAIL") and core.pos is None


def test_exit_at_2330_at_previous_close_minus_tick(gold):
    core = _core(warmup_bars=0)
    core.pos = dict(dir=1, entry=100000.0, R=500.0, stop=99500.0, k=0, entry_ts="2026-01-05T20:00:00")
    core.on_bar(datetime(2026, 1, 5, 23, 29), 100100, 100110, 100090, 100105)
    ev = core.on_bar(datetime(2026, 1, 5, 23, 30), 100120, 100130, 100100, 100125)
    ex = [e for e in ev if e["type"] == "EXIT"][0]
    assert ex["why"] == "EOW" and ex["price"] == 100104 and ex["at_prev_bar"] and core.pos is None


def test_force_window_end_and_pending_cancel(gold):
    core = _core(warmup_bars=0)
    core.on_bar(datetime(2026, 1, 5, 23, 28), 100000, 100010, 99990, 100000)
    core.pend = dict(dir=-1, level=99000.0, R=600.0, frm=0)
    core.pos = None
    ev = core.force_window_end(datetime(2026, 1, 5, 23, 30, 5))
    assert [e["type"] for e in ev] == ["CANCEL"] and core.pend is None


def test_restored_pending_fills_on_next_bar_after_restart(gold):
    """16 Dec 2026: a pending entry saved by an earlier process kept that process's bar index (frm ~16,360);
    after a restart the warm-up rebuilt i to ~16,000, so i > frm blocked the fill for ~6 hours."""
    core = _core(warmup_bars=0)
    core.i = 16000                                               # as after a fresh 16,000-bar warm-up
    core.restore(dict(dir=-1, level=124120.0, R=1100.0, frm=16360), None)
    assert core.pend["frm"] == 16000 and core.pos is None
    ev = core.on_bar(datetime(2026, 12, 16, 16, 5), 124200, 124210, 124100, 124110)   # low touches 124120
    assert [e["type"] for e in ev] == ["ENTRY"] and core.pos["entry"] == 124120.0 and core.pos["dir"] == -1
    core2 = _core(warmup_bars=0); core2.restore(None, None)
    assert core2.pend is None and core2.pos is None


def test_no_trading_outside_window_and_during_warmup(gold):
    core = _core(warmup_bars=0, ws=540, we=1410)
    core.pend = dict(dir=1, level=100000.0, R=500.0, frm=-1)
    ev = core.on_bar(datetime(2026, 1, 5, 8, 59), 99990, 100010, 99980, 100000)   # before 09:00
    assert any(e["type"] == "CANCEL" for e in ev) and core.pos is None
    core.trading = False; core.pend = dict(dir=1, level=100000.0, R=500.0, frm=-1)
    ev = core.on_bar(datetime(2026, 1, 5, 10, 0), 99990, 100010, 99980, 100000)
    assert ev == [] and core.pos is None


def test_pick_contract_skips_near_expiry(gold):
    ins = importlib.import_module("instruments")
    futs = [(date(2026, 12, 5), "GOLDM05DEC26FUT", "1"), (date(2027, 1, 5), "GOLDM05JAN27FUT", "2")]
    assert ins.pick(futs, date(2026, 11, 20))[1] == "GOLDM05DEC26FUT"
    assert ins.pick(futs, date(2026, 12, 1))[1] == "GOLDM05JAN27FUT"      # 4 days left <= ROLL_DAYS 5
    assert ins.pick(futs, date(2027, 1, 2)) is None


def test_journal_records_net_after_charges(gold):
    j = importlib.import_module("journal")
    net = j.record("GOLDM05JAN27FUT", dict(dir=1, entry=125000.0, price=125500.0, why="TRAIL1", entry_ts="2026-12-14T10:05:00"), "2026-12-14T14:00")
    s = j.summary("2026-12-14", "2026-12-14")
    assert s["trades"] == 1 and s["gross"] == pytest.approx(5000.0) and 200 < s["charges"] < 400 and net == pytest.approx(s["net"])
    assert "gold_trend" in j.format_summary(s, "x")


def test_silver_leg_on_by_default_and_switchable(gold, monkeypatch):
    keys = {i["key"]: i for i in gold.INSTRUMENTS}
    assert set(keys) == {"gold", "silver"} and gold.TOTAL_LOTS == 2
    assert keys["gold"]["mult"] == 10 and keys["gold"]["strategy"] == "gold_trend"
    assert keys["silver"]["name"] == "SILVERM" and keys["silver"]["mult"] == 5 and keys["silver"]["strategy"] == "silver_trend"
    monkeypatch.setenv("MCX_SILVER_ENABLED", "false"); _purge(); cfg = importlib.import_module("config")
    assert [i["key"] for i in cfg.INSTRUMENTS] == ["gold"] and cfg.DRY_RUN is True


def test_futures_filter_by_name(gold):
    ins = importlib.import_module("instruments")
    rows = [dict(exch_seg="MCX", name="GOLDM", instrumenttype="FUTCOM", expiry="05JAN2027", symbol="GOLDM05JAN27FUT", token="1"),
            dict(exch_seg="MCX", name="SILVERM", instrumenttype="FUTCOM", expiry="26FEB2027", symbol="SILVERM26FEB27FUT", token="2"),
            dict(exch_seg="MCX", name="SILVERM", instrumenttype="OPTFUT", expiry="26FEB2027", symbol="X", token="3")]
    assert [f[1] for f in ins.futures("SILVERM", rows)] == ["SILVERM26FEB27FUT"]
    assert [f[1] for f in ins.futures(None, rows)] == ["GOLDM05JAN27FUT"]


def test_journal_silver_uses_its_own_multiplier_and_strategy(gold):
    j = importlib.import_module("journal")
    j.record("GOLDM05JAN27FUT", dict(dir=1, entry=125000.0, price=125500.0, why="TRAIL1", entry_ts="2026-12-14T10:05:00"), "2026-12-14T14:00")
    j.record("SILVERM26FEB27FUT", dict(dir=-1, entry=150000.0, price=149000.0, why="EOW", entry_ts="2026-12-14T11:05:00"), "2026-12-14T23:29",
             strategy="silver_trend", mult=5, lots=1)
    s = j.summary("2026-12-14", "2026-12-14")
    assert s["trades"] == 2 and s["by"]["silver_trend"]["gross"] == pytest.approx(5000.0)       # 1000 pts x 5
    assert s["by"]["gold_trend"]["gross"] == pytest.approx(5000.0)                                # 500 pts x 10
    assert j.summary(strategy="silver_trend")["trades"] == 1
    txt = j.format_summary(s, "x", ["gold_trend", "silver_trend"])
    assert "silver_trend" in txt and "TOTAL" in txt
    assert 100 < s["by"]["silver_trend"]["charges"] < 300


def test_feed_keeps_each_instruments_bars_apart(gold):
    feed = importlib.import_module("feed")
    feed.register("GOLDM05JAN27FUT", "1"); feed.register("SILVERM26FEB27FUT", "2")
    t = datetime(2026, 12, 14, 10, 0)
    feed.note(125000.0, t, token="1"); feed.note(150000.0, t, token="2"); feed.note(150050.0, t.replace(second=30), token="2")
    assert feed.last_price("1") == 125000.0 and feed.last_price("2") == 150050.0 and feed.last_price() == 125000.0
    nxt = t + timedelta(minutes=1)
    assert feed.completed(None, nxt, "2") == [(t, 150000.0, 150050.0, 150000.0, 150050.0)]
    assert feed.completed(None, nxt, "1") == [(t, 125000.0, 125000.0, 125000.0, 125000.0)]


DATA = Path.home() / "mnt" / "Obsidian" / "data" / "GOLDM_Options_&_Futures_Data"
BT = Path.home() / "mnt" / "Obsidian" / "COMMODITY" / "MCX_C5_RESEARCH" / "results" / "m6_GOLDM_W3.csv"


@pytest.mark.skipif(not (DATA.exists() and BT.exists()), reason="research data not on this machine")
def test_replay_matches_backtest_2021(gold):
    rp = importlib.import_module("tools.replay")
    f = rp.load_continuous(str(DATA)); f = f[f.ts < "2022-01-01"]
    T = rp.replay(f); B = pd.read_csv(BT); B = B[B.entry_ts < "2021-12-31"]
    T["entry_ts"] = pd.to_datetime(T.entry_ts); B["entry_ts"] = pd.to_datetime(B.entry_ts)
    m = T.merge(B, on=["entry_ts", "dir"], suffixes=("", "_bt"))
    assert len(m) >= len(B) - 1 and (abs(m.entry - m.entry_bt) < 1e-6).all() and (abs(m.exit - m.exit_bt) < 1e-6).mean() > 0.99
