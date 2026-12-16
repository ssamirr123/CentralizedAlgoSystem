"""
Unit tests for trading/algos/NiftyPositionTrade (no network, no broker). The signal-replay test runs only when the
NIFTY spot data folder is present (it is on Samir's Mac, not in CI).
"""
from __future__ import annotations

import importlib
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

NPT = Path(__file__).resolve().parents[2] / "trading" / "algos" / "NiftyPositionTrade"
_MODS = ("config", "core", "instruments", "journal", "monitor", "log_setup", "tools")


def _purge():
    for name in list(sys.modules):
        if name.split(".")[0] in _MODS:
            del sys.modules[name]


@pytest.fixture()
def npt(monkeypatch, tmp_path):
    monkeypatch.delenv("NPT_LIVE", raising=False)
    _purge(); saved = list(sys.path); sys.path.insert(0, str(NPT))
    try:
        cfg = importlib.import_module("config")
        monkeypatch.setattr(cfg, "RUNTIME_DIR", tmp_path); monkeypatch.setattr(cfg, "JOURNAL_FILE", tmp_path / "journal.csv")
        yield cfg
    finally:
        sys.path[:] = saved; _purge()


def _core():
    return importlib.import_module("core")


# quarterly + some weekly expiries (2026-27, real dates)
EXPS = [date(2026, 12, 22), date(2026, 12, 29), date(2027, 1, 5), date(2027, 1, 27), date(2027, 3, 23), date(2027, 3, 30),
        date(2027, 6, 29), date(2027, 9, 28)]


def _script(monkeypatch, core, seq):
    """Replace colours() with a scripted list of (W, Wy, D, Dy) per call."""
    it = iter(seq)
    monkeypatch.setattr(core, "colours", lambda bars, week_end: next(it))


class _Px:
    """Price book: condor legs priced so that value = base_value (buys - sells) by default; set .bump to add points."""
    def __init__(self):
        self.bump = 0.0; self.missing = set()

    def __call__(self, exp, keys):
        base = [300.0, 100.0, 30.0, 10.0]           # debit 300 - 100 - 30 + 10 = 180
        out = {k: v for k, v in zip(keys, base) if k not in self.missing}
        if keys and keys[0] in out: out[keys[0]] += self.bump
        return out


def _day(core_mod, c, d, px, nxt=None):
    bars = [(d, 1, 1, 1, 1)] * 2
    return c.step(d, bars, 25012.0, px, EXPS, nxt or d + timedelta(days=1))


def test_paper_by_default_and_live_flag(npt, monkeypatch):
    assert npt.DRY_RUN is True and npt.ALGO_NAME == "NiftyPositionTrade"
    monkeypatch.setenv("NPT_LIVE", "true"); _purge(); cfg = importlib.import_module("config")
    assert cfg.DRY_RUN is False                    # main.py refuses to start in this case


def test_supertrend_turns_with_the_trend(npt):
    core = _core()
    up = [100 + i for i in range(40)]; down = [139 - 3 * i for i in range(30)]
    c = up + down; h = [x + 1 for x in c]; l = [x - 1 for x in c]
    d = core.supertrend_dirs(h, l, c)
    assert d[39] == 1 and d[-1] == -1 and d.index(-1) > 40


def test_week_key_puts_sunday_session_in_the_next_week(npt):
    core = _core()
    assert core.week_key(date(2026, 2, 1)) == core.week_key(date(2026, 2, 6))      # Budget Sunday -> week of Fri 6 Feb
    assert core.week_key(date(2026, 1, 30)) != core.week_key(date(2026, 2, 1))
    assert core.week_key(date(2026, 11, 8)) == core.week_key(date(2026, 11, 13))   # Muhurat Sunday


def test_strikes_and_quarterly_expiry(npt):
    core = _core()
    assert core.round_k(24986, 1000) == 25000 and core.round_k(23914, 1000) == 24000 and core.round_k(11251, 1000) == 11000
    assert core.condor_legs(core.PUT, 24000, 1000) == [(24000, "PE", 1), (23000, "PE", -1), (22000, "PE", -1), (21000, "PE", 1)]
    assert core.condor_legs(core.CALL, 25000, 1000)[3] == (28000, "CE", 1)
    assert core.quarterly_expiry(EXPS, date(2026, 11, 8), 45) == date(2026, 12, 29)   # 51 days, last Dec expiry
    assert core.quarterly_expiry(EXPS, date(2026, 11, 20), 45) == date(2027, 3, 30)   # Dec only 39 days away
    assert core.quarterly_expiry(EXPS, date(2027, 2, 20), 45) == date(2027, 6, 29)


def test_weekly_flip_entry_target_then_pullback_reentry(npt, monkeypatch):
    core = _core(); c = core.PositionCore(); c.wait = None; px = _Px()
    _script(monkeypatch, core, [(1, -1, 1, 1),        # Mon: weekly turned green -> call condor
                                (1, 1, 1, 1),         # target day
                                (1, 1, -1, 1),        # daily turns red (away)
                                (1, 1, 1, -1)])       # daily back to green -> re-entry
    ev = _day(core, c, date(2026, 11, 9), px)
    assert ev[-1]["type"] == "ENTRY" and c.pos["dir"] == 1 and c.pos["k"] == 25000 and c.pos["expiry"] == "2026-12-29"
    assert c.pos["debit"] == 180 and c.pos["target"] == 410                         # (1000 - 180) / 2
    px.bump = 410
    ev = _day(core, c, date(2026, 11, 10), px)
    assert [e["type"] for e in ev] == ["EXIT"] and ev[0]["why"] == "Target reached" and c.pos is None and c.wait == "away"
    px.bump = 0
    assert _day(core, c, date(2026, 11, 11), px) == [] and c.wait == "back"
    ev = _day(core, c, date(2026, 11, 12), px)
    assert ev[-1]["type"] == "ENTRY" and "back" in c.pos["why"]


def test_weekly_flip_against_closes_and_reverses_same_day(npt, monkeypatch):
    core = _core(); c = core.PositionCore(); c.wait = None; px = _Px()
    _script(monkeypatch, core, [(-1, 1, -1, -1), (1, -1, 1, -1)])
    _day(core, c, date(2026, 11, 2), px); assert c.pos["dir"] == -1
    ev = _day(core, c, date(2026, 11, 6), px)
    assert [e["type"] for e in ev] == ["EXIT", "ENTRY"] and ev[0]["why"] == "Weekly turned against" and c.pos["dir"] == 1


def test_budget_exit_no_entry_in_february_then_first_agreeing_day(npt, monkeypatch):
    core = _core(); c = core.PositionCore(); c.wait = None; px = _Px()
    _script(monkeypatch, core, [(1, -1, 1, 1),        # 20 Jan: enter
                                (1, 1, 1, 1),         # 29 Jan: last day before February -> exit
                                (1, 1, 1, 1),         # 10 Feb: budget month, no entry
                                (1, 1, 1, 1)])        # 1 Mar: first day after, weekly == daily -> enter
    exps = EXPS + [date(2027, 1, 26)]
    c.step(date(2027, 1, 20), [(0, 1, 1, 1, 1)] * 2, 25012, px, exps, date(2027, 1, 21)); assert c.pos
    ev = c.step(date(2027, 1, 29), [(0, 1, 1, 1, 1)] * 2, 25012, px, exps, date(2027, 2, 1))
    assert ev[0]["type"] == "EXIT" and ev[0]["why"] == "Before Budget month" and c.pos is None
    assert c.step(date(2027, 2, 10), [(0, 1, 1, 1, 1)] * 2, 25012, px, exps, date(2027, 2, 11)) == [] and c.pos is None
    ev = c.step(date(2027, 3, 1), [(0, 1, 1, 1, 1)] * 2, 25012, px, exps, date(2027, 3, 2))
    assert ev[-1]["type"] == "ENTRY" and c.pos["expiry"] == "2027-06-29"


def test_expiry_exit_then_entry_next_day(npt, monkeypatch):
    core = _core(); c = core.PositionCore(); c.wait = None; px = _Px()
    _script(monkeypatch, core, [(1, -1, 1, 1), (1, 1, 1, 1), (1, 1, 1, 1)])
    _day(core, c, date(2026, 11, 9), px)
    ev = _day(core, c, date(2026, 12, 29), px)
    assert [e["type"] for e in ev] == ["EXIT"] and ev[0]["why"] == "Expiry day" and c.pos is None and c.post_event
    ev = _day(core, c, date(2026, 12, 30), px)
    assert ev[-1]["type"] == "ENTRY" and c.pos["expiry"] == "2027-03-30"


def test_missing_leg_keeps_entry_armed(npt, monkeypatch):
    core = _core(); c = core.PositionCore(); c.wait = None; px = _Px()
    _script(monkeypatch, core, [(1, -1, 1, 1), (1, 1, 1, 1)])
    px.missing = {(28000, "CE")}
    ev = _day(core, c, date(2026, 11, 9), px)
    assert ev[-1]["type"] == "WAIT_PRICES" and c.pos is None and c.arm == 1
    px.missing = set()
    ev = _day(core, c, date(2026, 11, 10), px)
    assert ev[-1]["type"] == "ENTRY" and c.arm is None


def test_one_decision_per_day_and_state_roundtrip(npt, monkeypatch):
    core = _core(); c = core.PositionCore(); c.wait = None; px = _Px()
    _script(monkeypatch, core, [(1, -1, 1, 1)])
    _day(core, c, date(2026, 11, 9), px)
    assert _day(core, c, date(2026, 11, 9), px) == []                                # same day again: no-op
    d = core.PositionCore(); d.load(c.to_dict())
    assert d.pos == c.pos and d.last_day == "2026-11-09" and d.last_w == 1


def test_journal_net_after_charges_and_paper_fills(npt):
    j = importlib.import_module("journal")
    assert j.fill(100.0, "B") == pytest.approx(100.5) and j.fill(100.0, "S") == pytest.approx(99.5)
    pos = dict(dir=1, expiry="2026-12-29", k=25000, entry_date="2026-11-09", debit=180.0,
               legs=[[25000, "CE", 1, 300.0], [26000, "CE", -1, 100.0], [27000, "CE", -1, 30.0], [28000, "CE", 1, 10.0]])
    ex = {(25000, "CE"): 700.0, (26000, "CE"): 100.0, (27000, "CE"): 30.0, (28000, "CE"): 10.0}
    net = j.record(pos, ex, "2026-12-08T15:20", "Target reached")
    s = j.summary("2026-12-08", "2026-12-08")
    assert s["trades"] == 1 and s["gross"] == pytest.approx(400 * 65) and 150 < s["charges"] < 400 and net == pytest.approx(s["net"])
    assert "npt_condor" in j.format_summary(s, "x")


SPOT = Path.home() / "mnt" / "Obsidian" / "data" / "NIFTY_Option_&_Spot_Data" / "2018to2026_Nifty_Spot.csv"


@pytest.mark.skipif(not SPOT.exists(), reason="NIFTY spot data not on this machine")
def test_weekly_flips_match_the_report_on_real_prices(npt):
    """The report's 'weekly turned ... on this day' entries are all Fridays (completed weekly candles)."""
    import pandas as pd
    core = _core()
    x = pd.read_csv(SPOT)
    d = x.groupby("Date").agg(o=("Open", "first"), h=("High", "max"), l=("Low", "min"), c=("Close", "last")).reset_index()
    bars = [(date.fromisoformat(r.Date), r.o, r.h, r.l, r.c) for r in d.itertuples()]
    days = [b[0] for b in bars]
    def flip(day):
        i = days.index(day); W, Wy, _, _ = core.colours(bars[:i + 1], core.week_key(days[i + 1]) != core.week_key(day))
        return W, Wy
    for day, want in ((date(2022, 8, 5), 1), (date(2023, 3, 17), -1), (date(2023, 5, 26), 1), (date(2024, 10, 25), -1),
                      (date(2025, 5, 2), 1), (date(2026, 3, 6), -1)):
        W, Wy = flip(day)
        assert W == want and Wy == -want, day
