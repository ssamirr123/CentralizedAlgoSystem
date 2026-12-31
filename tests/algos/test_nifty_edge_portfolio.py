"""
Unit tests for trading/algos/NiftyEdgePortfolio (no network, no broker, no data files).

The algo uses flat module names (config, feed, strategies, ...) like the other
AngelOne algos, so every test runs with a clean module cache pointed at this
algo's folder.
"""
from __future__ import annotations

import importlib
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

ALGO = Path(__file__).resolve().parents[2] / "trading" / "algos" / "NiftyEdgePortfolio"
_MODS = ("config", "context", "feed", "instruments", "engine", "live_context", "monitor", "connectapi", "log_setup",
         "strategies", "state", "broker", "risk", "replay", "nep_btst_option_buy", "backfill_daily_pnl")


def _purge():
    for name in list(sys.modules):
        if name.split(".")[0] in _MODS:
            del sys.modules[name]


@pytest.fixture()
def nep(monkeypatch):
    monkeypatch.delenv("NEP_LIVE", raising=False)
    monkeypatch.setenv("BOT_DRY_RUN", "false")      # another algo's live switch must NOT affect this one
    _purge()
    sys.path.insert(0, str(ALGO))
    try:
        yield
    finally:
        sys.path.remove(str(ALGO))
        _purge()


def _batch_supertrend(h, l, c, n=10, mult=3.0):
    """Verbatim copy of the research backtest function (p12_investoruday.supertrend)."""
    N = len(c); tr = np.empty(N); tr[0] = h[0] - l[0]
    tr[1:] = np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))
    atr = np.empty(N); atr[:n] = tr[:n].mean()
    for i in range(n, N): atr[i] = (atr[i - 1] * (n - 1) + tr[i]) / n
    hl2 = (h + l) / 2; ub = hl2 + mult * atr; lb = hl2 - mult * atr; fu = ub.copy(); fl = lb.copy(); dr = np.ones(N, int)
    for i in range(1, N):
        fu[i] = ub[i] if (ub[i] < fu[i - 1] or c[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lb[i] if (lb[i] > fl[i - 1] or c[i - 1] < fl[i - 1]) else fl[i - 1]
        if dr[i - 1] == -1 and c[i] > fu[i - 1]: dr[i] = 1
        elif dr[i - 1] == 1 and c[i] < fl[i - 1]: dr[i] = -1
        else: dr[i] = dr[i - 1]
    return dr


def test_dry_run_is_the_default(nep):
    config = importlib.import_module("config")
    assert config.DRY_RUN is True
    assert config.PRODUCT_TYPE == "CARRYFORWARD"
    assert config.MANUAL_GUARD["auto_exit"] is False


def test_supertrend_incremental_equals_backtest(nep):
    st10 = importlib.import_module("strategies.st10")
    rng = np.random.default_rng(1)
    c = 20000 + np.cumsum(rng.normal(0, 15, 3000))
    h = c + rng.uniform(0, 20, 3000)
    l = c - rng.uniform(0, 20, 3000)
    want = _batch_supertrend(h, l, c)
    s = st10.Supertrend(10, 3.0)
    got = []
    for i in range(3000):
        s.update(h[i], l[i], c[i])
        if i >= 9:
            got.append(s.dir)
        if i == 1500:      # survives a save/restore round-trip mid-stream
            s = st10.Supertrend.from_dict(s.to_dict())
    assert got == list(want[9:])
    assert (np.diff(want) != 0).sum() > 50      # the test series actually flips


def test_charges_match_backtest_model(nep):
    ctx = importlib.import_module("context")
    # backtest chg(p, q, 'S', d) * q for 60 x 65 on 2026-06-02
    p, q = 60.0, 65
    prem = p * q; ex = prem * 0.0003503; sebi = prem * 1e-6
    want = 20 + ex + sebi + prem * 0.0015 + 0.18 * (20 + ex + sebi)
    assert ctx.charges(p, q, "SELL", date(2026, 6, 2)) == pytest.approx(want)


class FakeCtx:
    """Minimal in-memory context for rule tests."""

    def __init__(self, today, expiries, spot, chain):
        self.today, self._exp, self._spot, self._chain = today, expiries, spot, chain
        self.minute = 0
        self.opened, self.closed, self.st = [], [], {}

    def spot(self): return self._spot
    def option(self, e, k, opt): return self._chain.get((k, opt))
    def chain(self, e, opt, strikes): return {k: v for (k, o), v in self._chain.items() if o == opt and k in strikes}
    def liquid(self, e, k, opt): return True
    def expiries(self): return self._exp
    def nearest_expiry(self): return self._exp[0]
    def trading_sessions_until(self, e): return (e - self.today).days
    def sstate(self, s): return self.st.setdefault(s, {})
    def save(self): pass
    def can_enter(self, s, lots): return True
    def log(self, m): pass
    def open_legs(self, s): return [l for l in self.opened if l.status == "OPEN"]

    def open_leg(self, leg, reason):
        from strategies.base import Strategy
        leg.entry_price = self.option(None, leg.strike, leg.opt)
        leg.entry_dt = f"{self.today} 09:20"
        Strategy.set_stops(leg)
        self.opened.append(leg)
        return leg

    def close_leg(self, leg, reason):
        leg.status = "CLOSED"
        leg.exit_reason = reason
        self.closed.append((leg.opt, reason, self.minute))
        return True


def test_strangle60_picks_nearest_60_and_stops_on_close(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.strangle60").Strangle60
    d = date(2026, 6, 2)
    chain = {(25000 + 50 * i, "CE"): max(0.5, 150 - 25 * i) for i in range(0, 12)}      # 150,125,100,75,50,...
    chain.update({(25000 - 50 * i, "PE"): max(0.5, 140 - 22 * i) for i in range(0, 12)})  # 140,118,96,74,52,...
    ctx = FakeCtx(d, [d], 25010.0, chain)
    s = S(config.STRANGLE60, lots=1, tag="T", lot_size=65)
    for m in range(0, 6):
        ctx.minute = m
        s.on_minute(ctx)
    picked = ctx.st["strangle60"]["picked"]
    assert picked == {"CE": 25200, "PE": 24800}        # CE: 50 (diff 10) beats 75 (diff 15); PE: 52 beats 74
    assert {l.opt: l.sl for l in ctx.opened} == {"CE": 100.0, "PE": 104.0}
    ctx.minute = 6
    chain[(25200, "CE")] = 99.95                       # just below 2x entry: no stop
    s.on_minute(ctx)
    assert ctx.closed == []
    ctx.minute = 7
    chain[(25200, "CE")] = 100.0                       # close reaches 2x entry
    s.on_minute(ctx)
    assert ("CE", "SL", 7) in ctx.closed
    ctx.minute = 360
    s.on_minute(ctx)
    assert ("PE", "TIME_1515", 360) in ctx.closed


def test_strangle60_skips_non_expiry_and_far_premiums(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.strangle60").Strangle60
    d = date(2026, 6, 1)
    ctx = FakeCtx(d, [date(2026, 6, 2)], 25000.0, {(25000, "CE"): 60.0, (25000, "PE"): 60.0})
    s = S(config.STRANGLE60, lots=1, tag="T", lot_size=65)
    for m in range(0, 10):
        ctx.minute = m
        s.on_minute(ctx)
    assert ctx.opened == []                             # not expiry day
    ctx2 = FakeCtx(d, [d], 25000.0, {(25000, "CE"): 100.0, (25000, "PE"): 60.0})
    for m in range(0, 10):
        ctx2.minute = m
        s.on_minute(ctx2)
    assert ctx2.opened == []                            # CE best premium 100 is > Rs18 from 60


def test_state_round_trip_keeps_overnight_legs(nep, tmp_path, monkeypatch):
    config = importlib.import_module("config")
    monkeypatch.setattr(config, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / "state.json")
    store = importlib.import_module("state.store")
    Leg = importlib.import_module("context").Leg
    st = store.load()
    leg = Leg(strategy="otm4_1day", tag="NEP_OTM4", expiry="2026-06-02", strike=25200, opt="CE", qty=65, entry_price=40.0, sl=60.0)
    store.put_leg(st, leg)
    st["sstates"]["st10"] = {"prev_dir": -1}
    store.save(st)
    st2 = store.load()
    assert [l.id for l in store.legs(st2)] == [leg.id]
    assert st2["sstates"]["st10"]["prev_dir"] == -1


def test_paper_fill_uses_ltp_minus_slippage(nep, monkeypatch):
    importlib.import_module("config")
    feed = importlib.import_module("feed")
    orders = importlib.import_module("broker.orders")
    monkeypatch.setattr(feed, "get_ltp", lambda token, exchange=None, fallback_rest=True: 61.0)
    assert orders.execute("NIFTY02JUN2625150CE", "123", 65, "SELL", "NEP_S60") == (65, 60.5)
    assert orders.execute("NIFTY02JUN2625150CE", "123", 65, "BUY", "NEP_S60") == (65, 61.5)


def test_holiday_guard_needs_the_index_to_move(nep):
    config = importlib.import_module("config")
    feed = importlib.import_module("feed")
    config.objconn = None
    tick = lambda px: feed._on_data(None, {"token": config.INDEX_TOKEN, "last_traded_price": int(px * 100)})
    for _ in range(50):                 # holiday: the feed only repeats yesterday's close
        tick(24500.0)
    assert feed.market_live() is False
    for px in (24501.0, 24503.5, 24499.0):   # a real session: the index moves
        tick(px)
    assert feed.market_live() is True


class _RestOnly:
    def __init__(self, prices):
        self.prices = list(prices)

    def ltpData(self, exch, sym, tok):
        return {"data": {"ltp": self.prices.pop(0)}}


def test_holiday_guard_rest_fallback_when_websocket_is_down(nep):
    config = importlib.import_module("config")
    feed = importlib.import_module("feed")
    config.objconn = _RestOnly([24500.0, 24500.0, 24500.0])
    assert feed.market_live() is False and feed.market_live() is False and feed.market_live() is False
    config.objconn = _RestOnly([24510.0])
    assert feed.market_live() is True          # 24500 -> 24510 across two samples


class StbtCtx(FakeCtx):
    """FakeCtx + 1-min spot bars and entry_expiry for the STBT strategy."""

    def __init__(self, today, expiries, chain, bars):
        super().__init__(today, expiries, None, chain)
        self.bars = bars                     # {minute: (o, h, l, c)}

    def spot_bars(self, n):
        return [(j, *b) for j, b in sorted(self.bars.items()) if j <= self.minute]

    def entry_expiry(self):
        return self._exp[1] if self._exp[0] == self.today and len(self._exp) > 1 else self._exp[0]


def test_stbt_breakout_sells_itm_against_it_and_uses_spot_stops(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.stbt").Stbt
    d, nd = date(2026, 6, 1), date(2026, 6, 2)
    bars = {j: (25000.0, 25040.0, 24960.0, 25000.0) for j in range(120)}         # range 24960-25040
    bars.update({j: (25000.0, 25030.0, 24990.0, 25010.0) for j in range(120, 150)})
    bars[150] = (25030.0, 25060.0, 25030.0, 25052.0)                               # close > high -> UP
    chain = {(25250, "PE"): 230.0, (24850, "CE"): 240.0}
    ctx = StbtCtx(d, [date(2026, 6, 4)], chain, bars)
    s = S(config.STBT, lots=1, tag="T", lot_size=65)
    for m in range(0, 151):
        ctx.minute = m
        s.on_minute(ctx)
    assert [(l.strike, l.opt) for l in ctx.opened] == [(25250, "PE")]           # ATM 25050 + 200, sold PE
    leg = ctx.opened[0]
    assert leg.meta["dir"] == "UP" and leg.meta["spot_sl"] == round(25052 * 0.995, 2)
    assert leg.sl is None and leg.disaster_sl == 460.0                           # 2x safety stop only
    for m in range(151, 375):                                                    # no second trade, no stop
        ctx.minute = m
        ctx.bars[m] = (25050.0, 25060.0, 25040.0, 25050.0)
        s.on_minute(ctx)
    assert len(ctx.opened) == 1 and ctx.closed == []
    # next session: a low touching the spot stop at 09:22 -> exit
    ctx.today, ctx.bars = nd, {j: (25000.0, 25010.0, 24990.0, 25000.0) for j in range(7)}
    ctx.bars[7] = (24950.0, 24960.0, 24920.0, 24930.0)
    for m in range(0, 8):
        ctx.minute = m
        s.on_minute(ctx)
    assert ctx.closed == [("PE", "SL_SPOT_NEXTDAY", 7)]


def test_stbt_time_exit_and_late_breakout_skip(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.stbt").Stbt
    d, nd = date(2026, 6, 1), date(2026, 6, 2)
    bars = {j: (25000.0, 25040.0, 24960.0, 25000.0) for j in range(120)}
    bars[120] = (24990.0, 24990.0, 24940.0, 24950.0)                              # close < low -> DOWN
    ctx = StbtCtx(d, [date(2026, 6, 4)], {(24750, "CE"): 300.0}, bars)
    s = S(config.STBT, lots=1, tag="T", lot_size=65)
    for m in range(0, 121):
        ctx.minute = m
        s.on_minute(ctx)
    assert [(l.strike, l.opt) for l in ctx.opened] == [(24750, "CE")]          # ATM 24950 - 200, sold CE
    ctx.today, ctx.bars = nd, {j: (24900.0, 24910.0, 24890.0, 24900.0) for j in range(25)}
    for m in range(0, 25):
        ctx.minute = m
        s.on_minute(ctx)
    assert ctx.closed == [("CE", "TIME_0935", 20)]
    # restart long after the breakout: the strategy must not enter late
    ctx2 = StbtCtx(d, [date(2026, 6, 4)], {(24750, "CE"): 300.0}, dict(bars))
    s2 = S(config.STBT, lots=1, tag="T", lot_size=65)
    ctx2.minute = 140
    s2.on_minute(ctx2)
    assert ctx2.opened == []


def test_feed_builds_1min_index_bars_from_ticks(nep):
    from datetime import datetime
    feed = importlib.import_module("feed")
    t = datetime(2026, 6, 1, 9, 15, 5)
    for sec, px in ((5, 25000.0), (20, 25010.0), (40, 24990.0), (59, 25002.0)):
        feed._note_index_bar(px, now=t.replace(second=sec))
    feed._note_index_bar(25003.0, now=t.replace(minute=16, second=1))
    bars, partial = feed.index_bars(t.date())
    assert bars[0] == (25000.0, 25010.0, 24990.0, 25002.0) and bars[1] == (25003.0,) * 4
    assert partial == {0}                                   # first tick of the day: may be incomplete -> API backfill


def test_live_spot_bars_aggregate_ticks_and_stop_at_a_gap(nep, monkeypatch):
    import time as _t
    feed = importlib.import_module("feed")
    LC = importlib.import_module("live_context").LiveContext
    d = date(2026, 6, 1)
    m1 = {j: (100.0 + j, 101.0 + j, 99.0 + j, 100.5 + j) for j in range(0, 25) if j != 13}
    monkeypatch.setattr(feed, "index_bars", lambda day=None: (m1, set()))
    ctx = LC.__new__(LC)
    ctx.today, ctx.minute = d, 24
    ctx._bars_cache, ctx._api_m1, ctx._api_day, ctx._last_backfill = {}, {}, d, _t.time()   # no API call
    b10 = ctx.spot_bars(10)
    assert b10 == [(0, 100.0, 110.0, 99.0, 109.5)]           # bar 1 (minutes 10-19) has a gap -> not returned yet
    assert [b[0] for b in ctx.spot_bars(1)] == list(range(13))
    m1[13] = (113.0, 114.0, 112.0, 113.5)                    # gap filled (e.g. by backfill) -> picked up next call
    ctx._bars_cache = {}
    assert [b[0] for b in ctx.spot_bars(10)] == [0, 1]


def test_stbt_spot_sl_catches_up_a_missed_minute(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.stbt").Stbt
    d = date(2026, 6, 1)
    bars = {j: (25000.0, 25040.0, 24960.0, 25000.0) for j in range(120)}
    bars[120] = (25030.0, 25060.0, 25030.0, 25052.0)                               # UP breakout
    ctx = StbtCtx(d, [date(2026, 6, 4)], {(25250, "PE"): 230.0}, bars)
    s = S(config.STBT, lots=1, tag="T", lot_size=65)
    for m in range(0, 121):
        ctx.minute = m
        s.on_minute(ctx)
    assert len(ctx.opened) == 1
    ctx.minute = 121                                    # minute 121's candle not available yet (failed fetch)
    s.on_minute(ctx)
    assert ctx.closed == []
    ctx.bars[121] = (25000.0, 25010.0, 24900.0, 24950.0)                           # it touched the stop (24926.74)
    ctx.bars[122] = (24950.0, 24990.0, 24940.0, 24980.0)                           # the next one did not
    ctx.minute = 122
    s.on_minute(ctx)
    assert ctx.closed == [("PE", "SL_SPOT", 122)]


def test_bars_are_saved_and_reused_for_restart_and_history(nep, monkeypatch, tmp_path):
    import time as _t
    from datetime import date as _d
    config = importlib.import_module("config")
    feed = importlib.import_module("feed")
    instruments = importlib.import_module("instruments")
    LC = importlib.import_module("live_context").LiveContext
    monkeypatch.setattr(config, "BARS_DIR", tmp_path)
    d0, d1 = _d(2026, 6, 1), _d(2026, 6, 2)
    full = {j: (100.0 + j, 101.0 + j, 99.0 + j, 100.5 + j) for j in range(375)}
    monkeypatch.setattr(feed, "index_bars", lambda day=None: (full, {0}))
    c0 = LC.__new__(LC)
    c0.today, c0.minute = d0, 374
    c0._bars_cache, c0._api_m1, c0._api_day, c0._last_backfill = {}, {}, d0, _t.time()
    c0.persist_bars()
    saved = c0._load_day_bars(d0)
    assert len(saved) == 374 and 0 not in saved           # the possibly-partial first minute is not saved
    saved[0] = full[0]                                     # pretend the backfill filled it
    import json, os
    with open(os.path.join(str(tmp_path), "2026-06-01.json"), "w") as fh:
        json.dump({str(k): list(v) for k, v in saved.items()}, fh)
    calls = []
    c1 = LC.__new__(LC)
    c1.today = d1
    c1._candles = lambda *a, **k: calls.append(a) or []
    monkeypatch.setattr(instruments, "previous_trading_days", lambda d, n: [d0])
    h = c1.spot_history_bars(10, 1)
    assert calls == []                                     # no getCandleData: read from the saved file
    assert h[0] == ("2026-06-01", 0, 100.0, 110.0, 99.0, 109.5) and len(h) == 38


def test_journal_strategy_summary(nep, monkeypatch, tmp_path):
    import csv
    config = importlib.import_module("config")
    monkeypatch.setattr(config, "JOURNAL_FILE", tmp_path / "journal.csv")
    journal = importlib.import_module("state.journal")
    with open(config.JOURNAL_FILE, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=journal.FIELDS)
        w.writeheader()
        for s, dt, n in (("st10", "2026-11-27 10:00:00", -1200.0), ("stbt", "2026-11-27 09:35:00", 3400.0),
                         ("btst9", "2026-11-26 09:20:00", -300.0)):
            w.writerow(dict(strategy=s, exit_dt=dt, gross_rs=n + 50, charges_rs=50, net_rs=n))
    day = journal.summary("2026-11-27", "2026-11-27")
    assert set(day) == {"st10", "stbt"} and day["stbt"]["net"] == 3400.0 and day["st10"]["wins"] == 0
    assert journal.summary()["btst9"]["trades"] == 1
    assert "TOTAL" in journal.format_summary(day, "x")


# ---------------------------------------------------------------- upsurge (P44 option buying)
def test_upsurge_indicator_runner_equals_batch(nep):
    ind = importlib.import_module("indicators")
    rng = np.random.default_rng(3)
    c = 25000 + np.cumsum(rng.normal(0, 8, 1500)); h = c + abs(rng.normal(0, 5, 1500)); l = c - abs(rng.normal(0, 5, 1500))
    for k in (1, 50, 125):
        for stm, bbk in ((3.0, 3.5), (4.0, 3.0)):
            b = ind.compute(h[:1375 + k], l[:1375 + k], c[:1375 + k], st_mult=stm, bb_k=bbk)
            r = ind.Runner(h[:1375], l[:1375], c[:1375], st_mult=stm, bb_k=bbk).last(h[1375:1375 + k], l[1375:1375 + k], c[1375:1375 + k])
            assert bool(b["st_up"][-1]) == bool(r["st_up"])
            for x in ("rsi", "bbu", "bbl", "wr", "adx"):
                assert abs(float(b[x][-1]) - float(r[x])) < 1e-6


class _StubRunner:
    def __init__(self, vals): self.vals = vals
    def last(self, H, L, C): return dict(self.vals)


class _UpCtx(FakeCtx):
    def fut_bars(self, n): return [(j, 25000.0, 25010.0, 24990.0, 25005.0) for j in range((self.minute + 1) // n)]
    spot_bars = fut_bars


def test_upsurge_ce_buys_near_250_trails_stop_and_exits(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.upsurge").UpsurgeCE
    d = date(2026, 6, 2)
    chain = {(25000, "CE"): 240.0, (25100, "CE"): 180.0, (24900, "CE"): 300.0}
    ctx = _UpCtx(d, [d], 25000.0, chain)
    s = S(config.UPSURGE_CE, lots=3, tag="T", lot_size=65)
    vals = dict(st_up=True, rsi=80.0, bbu=24000.0, bbl=0.0, wr=-5.0, adx=20.0)
    s._setup = (d.isoformat(), (_StubRunner(vals), 24000.0, 23000.0))        # R1 below the close -> signal
    ctx.minute = 2
    s.on_minute(ctx)                                                           # first 3-min bar closes 09:17
    leg = ctx.opened[0]
    assert (leg.strike, leg.side, leg.qty, leg.sl) == (25000, "BUY", 195, 204.0)   # nearest Rs250, 3 lots, 15% stop
    ctx.minute = 3
    chain[(25000, "CE")] = 280.0                                               # +16.7% -> stop trails +15% of entry
    s.on_minute(ctx)
    assert ctx.st["upsurge_ce"]["stops"][leg.id][0] == 240.0
    ctx.minute = 4
    chain[(25000, "CE")] = 239.0                                               # below the trailed stop
    s.on_minute(ctx)
    assert ("CE", "SL", 4) in ctx.closed
    ctx.minute = 5
    s.on_minute(ctx)                                                           # bar where a position was open: no entry
    assert len(ctx.opened) == 1
    ctx.minute = 8
    s.on_minute(ctx)                                                           # next bar: re-entry allowed
    assert len(ctx.opened) == 2 and ctx.st["upsurge_ce"]["entries"] == 2
    vals["st_up"] = False
    ctx.minute = 11
    s.on_minute(ctx)                                                           # Supertrend turns down -> exit
    assert ("CE", "ST_EXIT", 11) in ctx.closed


def test_upsurge_pe_waits_for_0920_and_exits_1515(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.upsurge").UpsurgePE
    d = date(2026, 6, 2)
    ctx = _UpCtx(d, [d], 25000.0, {(25000, "PE"): 255.0})
    s = S(config.UPSURGE_PE, lots=3, tag="T", lot_size=65)
    vals = dict(st_up=False, rsi=20.0, bbu=0.0, bbl=26000.0, wr=-90.0, adx=25.0)
    s._setup = (d.isoformat(), (_StubRunner(vals), 26000.0, 26000.0))       # close below S1 and lower band
    ctx.minute = 2
    s.on_minute(ctx)
    assert ctx.opened == []                                                    # 09:17 bar skipped
    ctx.minute = 5
    s.on_minute(ctx)
    assert ctx.opened[0].sl == 204.0 and ctx.opened[0].side == "BUY"          # 20% stop
    ctx.minute = 360
    s.on_minute(ctx)
    assert ("PE", "TIME_1515", 360) in ctx.closed


def test_long_legs_exit_with_sell_and_rest_a_sell_stop(nep, capsys):
    from context import Leg
    lc = importlib.import_module("live_context")
    orders = importlib.import_module("broker.orders")
    assert lc._exit_side(Leg(strategy="x", tag="t", expiry="2026-06-02", strike=1, opt="CE", qty=65, side="BUY")) == "SELL"
    assert lc._exit_side(Leg(strategy="x", tag="t", expiry="2026-06-02", strike=1, opt="CE", qty=65)) == "BUY"
    oid = orders.place_stoploss("SYM", "1", 65, 100.0, "T", side="SELL")
    assert oid.startswith("DRYRUN-SL") and "STOPLOSS SELL SYM" in capsys.readouterr().out


def test_disaster_stop_is_side_aware(nep):
    config = importlib.import_module("config")
    guard = importlib.import_module("risk.guard")
    store = importlib.import_module("state.store")
    from context import Leg
    st = store._fresh()
    long_leg = Leg(strategy="upsurge_ce", tag="t", expiry="2026-06-02", strike=1, opt="CE", qty=65, side="BUY",
                   token="L1", entry_price=200.0, disaster_sl=140.0)
    short_leg = Leg(strategy="st10", tag="t", expiry="2026-06-02", strike=1, opt="PE", qty=65, token="S1",
                    entry_price=100.0, disaster_sl=300.0)
    store.put_leg(st, long_leg); store.put_leg(st, short_leg)
    closed = []

    class C:
        pass
    ctx = C(); ctx.st = st
    ctx.close_leg = lambda leg, reason: closed.append((leg.token, reason))
    config.ltp.update({"L1": 150.0, "S1": 150.0})
    guard.intrabar(ctx)
    assert closed == []                                  # long above its stop, short below its stop
    config.ltp.update({"L1": 139.0})
    guard.intrabar(ctx)
    assert closed == [("L1", "DISASTER_SL")]


def test_feed_tracks_future_bars_separately(nep):
    from datetime import datetime
    feed = importlib.import_module("feed")
    feed.config.sws = None
    feed.set_future("FUT1")
    t = datetime(2026, 6, 1, 9, 15, 5)
    feed._note_bar(feed._fut["bars"], 25100.0, now=t)
    feed._note_bar(feed._fut["bars"], 25120.0, now=t.replace(second=30))
    bars, _ = feed.future_bars(t.date())
    assert bars[0] == (25100.0, 25120.0, 25100.0, 25120.0)
    assert feed.index_bars(t.date()) == ({}, set())     # index bars untouched


def test_upsurge_live_paper_path_buy_entry_sell_exit_and_journal(nep, monkeypatch, tmp_path, capsys):
    """End-to-end through LiveContext in DRY_RUN: BUY fill at LTP+slippage, resting SELL stop, SELL exit, journal P&L sign."""
    config = importlib.import_module("config")
    lc = importlib.import_module("live_context")
    instruments = importlib.import_module("instruments")
    store = importlib.import_module("state.store")
    journal = importlib.import_module("state.journal")
    S = importlib.import_module("strategies.upsurge").UpsurgeCE
    monkeypatch.setattr(config, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(config, "JOURNAL_FILE", tmp_path / "journal.csv")
    monkeypatch.setattr(config, "MARGIN_CHECK", False)
    monkeypatch.setattr(lc, "_market_open_now", lambda: True)
    guard = importlib.import_module("risk.guard")
    from datetime import datetime as _dt

    class _Clock(_dt):                                       # the real risk gate checks market hours on the clock
        @classmethod
        def now(cls, tz=None): return _dt(2026, 6, 2, 10, 0, 0)
    monkeypatch.setattr(guard, "datetime", _Clock)
    monkeypatch.setattr(instruments, "lookup", lambda e, k, o: (f"NIFTY{k}{o}", f"T{k}{o}"))
    config.sws = None
    config.objconn = None
    d = date.today()
    config.ltp.update({"T25000CE": 240.0, "T25100CE": 180.0, "T24900CE": 300.0, config.INDEX_TOKEN: 25000.0})
    ctx = lc.LiveContext(store._fresh())
    ctx.today = d
    monkeypatch.setattr(ctx, "expiries", lambda: [d])
    monkeypatch.setattr(ctx, "chain", lambda e, opt, ks: {k: config.ltp[f"T{k}{opt}"] for k in ks if f"T{k}{opt}" in config.ltp})
    monkeypatch.setattr(ctx, "fut_bars", lambda n: [(j, 1.0, 1.0, 1.0, 25005.0) for j in range((ctx.minute + 1) // n)])
    s = S(config.UPSURGE_CE, lots=3, tag="NEP_UPCE", lot_size=65)
    s._setup = (d.isoformat(), (_StubRunner(dict(st_up=True, rsi=80.0, bbu=24000.0, bbl=0.0, wr=-5.0, adx=20.0)), 24000.0, 23000.0))
    ctx.minute = 2
    s.on_minute(ctx)
    out = capsys.readouterr().out
    legs = store.legs(ctx.st)
    assert len(legs) == 1 and legs[0].side == "BUY" and legs[0].qty == 195
    assert legs[0].entry_price == 240.5 and legs[0].sl == round(240.5 * 0.85, 2)        # paper fill = LTP + 0.5
    assert "[DRY RUN] BUY NIFTY25000CE qty=195 filled @240.5" in out
    assert f"STOPLOSS SELL NIFTY25000CE qty=195 trigger={round(240.5 * 0.70, 2)}" in out   # resting stop below the market
    ctx.minute = 3
    config.ltp["T25000CE"] = 200.0                                                         # below the 15% stop (204.43)
    s.on_minute(ctx)
    out = capsys.readouterr().out
    assert "[DRY RUN] SELL NIFTY25000CE qty=195 filled @199.5" in out and "[EXIT] [upsurge_ce] SL SELL" in out
    assert store.legs(ctx.st) == []
    import csv
    with open(config.JOURNAL_FILE) as fh:
        r = list(csv.DictReader(fh))[-1]
    assert float(r["gross_rs"]) == round((199.5 - 240.5) * 195, 2)                       # a long loses when price falls
    assert float(r["net_rs"]) < float(r["gross_rs"])


def test_upsurge_history_download_waits_for_startup_delay(nep, monkeypatch):
    """No getCandleData before ctx.history_not_before; waiting is not a failed warm-up (no 15-min retry lock)."""
    import time as _t
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.upsurge").UpsurgePE
    d = date(2026, 6, 2)
    ctx = _UpCtx(d, [d], 25000.0, {})
    calls = []

    def hist(n, days):
        calls.append((n, days))
        return [("2026-06-01", j, 25000.0 + j, 25010.0 + j, 24990.0 + j, 25005.0 + j) for j in range(125)]

    ctx.spot_history_bars = hist
    ctx.history_not_before = _t.time() + 300
    s = S(config.UPSURGE_PE, lots=3, tag="T", lot_size=65)
    ctx.minute = -1
    assert s._day_setup(ctx) is None and calls == []
    assert getattr(s, "_setup_fail", (None,))[0] is None
    ctx.history_not_before = _t.time() - 1               # delay over: downloads at once, no retry wait
    assert s._day_setup(ctx) is not None and len(calls) == 1
    assert config.WARMUP_DELAY_SEC == 300


# ---------------------------------------------------------------- history: download once, end-of-day backfill
def _hist_ctx(nep_mods, monkeypatch, tmp_path, today, prev_days, api_days):
    """LiveContext with bar folders in tmp_path; getCandleData answers full 1-min days for dates in api_days."""
    from datetime import datetime as _dt
    config, feed, instruments, LC = nep_mods
    monkeypatch.setattr(config, "BARS_DIR", tmp_path / "bars")
    monkeypatch.setattr(config, "BARS_FUT_DIR", tmp_path / "bars_fut")
    monkeypatch.setattr(instruments, "previous_trading_days", lambda d, n: prev_days[-n:] if n > 0 else [])
    monkeypatch.setattr(feed, "future_token", lambda: None)
    calls = []

    def candles(frm, to, minutes, exchange=None, token=None, retries=None):
        calls.append((frm.date(), minutes, token))
        if frm.date() not in api_days:
            return []
        return [(_dt.combine(frm.date(), _dt.min.time()).replace(hour=9, minute=15) + __import__("datetime").timedelta(minutes=j),
                 100.0 + j, 101.0 + j, 99.0 + j, 100.5 + j) for j in range(375)]
    c = LC.__new__(LC)
    c.today = today
    c._candles = candles
    return c, calls


def _nep_mods():
    return (importlib.import_module("config"), importlib.import_module("feed"),
            importlib.import_module("instruments"), importlib.import_module("live_context").LiveContext)


def test_history_day_is_downloaded_once_then_read_from_file(nep, monkeypatch, tmp_path):
    from datetime import date as _d
    d1, d2, today = _d(2026, 6, 1), _d(2026, 6, 2), _d(2026, 6, 3)
    c, calls = _hist_ctx(_nep_mods(), monkeypatch, tmp_path, today, [d1, d2], {d1, d2})
    h = c.spot_history_bars(3, 2)
    assert len(calls) == 2 and all(m == 1 for _, m, _ in calls)        # one 1-min download per missing day
    assert len(h) == 2 * 125 and c.history_missing == []
    assert (tmp_path / "bars" / "2026-06-01.json").exists()             # saved
    calls.clear()
    h2 = c.spot_history_bars(3, 2)
    assert calls == [] and h2 == h                                       # next time: files only, no API call


def test_history_missing_day_makes_upsurge_not_ready(nep, monkeypatch, tmp_path):
    from datetime import date as _d
    config = importlib.import_module("config")
    d1, d2, today = _d(2026, 6, 1), _d(2026, 6, 2), _d(2026, 6, 3)
    c, calls = _hist_ctx(_nep_mods(), monkeypatch, tmp_path, today, [d1, d2], {d1})      # d2: API fails
    logs = []
    c.log = logs.append
    c.minute = -1
    c.history_not_before = 0.0
    S = importlib.import_module("strategies.upsurge").UpsurgePE
    s = S(config.UPSURGE_PE, lots=3, tag="T", lot_size=65)
    assert s._day_setup(c) is None
    assert c.history_missing == ["2026-06-02"]
    assert any("NOT READY" in m and "2026-06-02" in m for m in logs)
    assert s._setup_fail[0] == today.isoformat()                         # retried later, not cached as ok


def test_end_of_day_backfill_downloads_only_unsaved_sessions(nep, monkeypatch, tmp_path, capsys):
    from datetime import date as _d
    d1, d2, today = _d(2026, 6, 1), _d(2026, 6, 2), _d(2026, 6, 3)
    c, calls = _hist_ctx(_nep_mods(), monkeypatch, tmp_path, today, [d1, d2], {d1, d2, today})
    c._save_day(d1, {j: (1.0, 1.0, 1.0, 1.0) for j in range(375)}, False)   # d1 already saved
    done, failed = c.backfill_history(days=3, fut_days=3)
    assert [d for d, _, _ in calls] == [d2, today] and done == 2 and failed == []
    assert "2 of 2 missing day(s) downloaded and saved" in capsys.readouterr().out
    calls.clear()
    assert c.backfill_history(days=3, fut_days=3) == (0, [])              # nothing left to fetch
    assert calls == []


def test_history_calls_are_paced_and_logged_as_api(nep, monkeypatch, capsys):
    orders = importlib.import_module("broker.orders")
    config = importlib.import_module("config")
    clock = [1000.0]; sleeps = []
    monkeypatch.setattr(orders.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(orders.time, "sleep", lambda s: (sleeps.append(round(s, 2)), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(orders, "_hist_last", 0.0); monkeypatch.setattr(orders, "_last", 0.0)
    assert orders._retry(lambda a: {"ok": 1}, "getCandleData", api=True) == {"ok": 1}
    sleeps.clear()
    assert orders._retry(lambda a: {"ok": 2}, "getCandleData", api=True) == {"ok": 2}
    assert sleeps and max(sleeps) >= config.HISTORY_MIN_INTERVAL - 0.01      # second call waited ~1 s

    def denied(a):
        raise RuntimeError("Access denied because of exceeding access rate")
    assert orders._retry(denied, "getCandleData", retries=2, delay=2.0, api=True) is None
    out = capsys.readouterr().out
    assert "[API RETRY] getCandleData 1/2" in out and "[API FAILED] getCandleData" in out and "[ORDER" not in out


def test_straddle0920_sells_atm_on_expiry_and_stops_each_leg_at_30pct(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.straddle0920").Straddle0920
    assert "straddle0920" in importlib.import_module("strategies").REGISTRY
    assert config.STRADDLE0920["sl_mult"] == 1.3 and config.STRADDLE0920["entry_minute"] == 5
    d = date(2026, 6, 2)
    chain = {(25000, "CE"): 100.0, (25000, "PE"): 90.0, (25050, "CE"): 75.0, (25050, "PE"): 115.0}
    ctx = FakeCtx(d, [d], 25020.0, chain)                 # 25020 -> ATM 25000
    s = S(config.STRADDLE0920, lots=1, tag="T", lot_size=65)
    for m in range(0, 5):
        ctx.minute = m
        s.on_minute(ctx)
    assert ctx.opened == []                               # nothing before the 09:20 close
    ctx.minute = 5
    s.on_minute(ctx)
    assert {(l.strike, l.opt) for l in ctx.opened} == {(25000, "CE"), (25000, "PE")}
    assert {l.opt: l.sl for l in ctx.opened} == {"CE": 130.0, "PE": 117.0}
    ctx.minute = 6
    s.on_minute(ctx)                                      # same minute logic must not re-enter
    assert len(ctx.opened) == 2
    chain[(25000, "CE")] = 129.95                         # just below 1.3x: no stop
    ctx.minute = 7
    s.on_minute(ctx)
    assert ctx.closed == []
    chain[(25000, "CE")] = 130.0                          # close reaches 1.3x entry
    ctx.minute = 8
    s.on_minute(ctx)
    assert ctx.closed == [("CE", "SL", 8)]
    ctx.minute = 360
    s.on_minute(ctx)
    assert ("PE", "TIME_1515", 360) in ctx.closed
    assert len(ctx.opened) == 2                           # one trade per day


def test_straddle0920_skips_non_expiry_days(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies.straddle0920").Straddle0920
    d = date(2026, 6, 1)
    ctx = FakeCtx(d, [date(2026, 6, 2)], 25000.0, {(25000, "CE"): 100.0, (25000, "PE"): 100.0})
    s = S(config.STRADDLE0920, lots=1, tag="T", lot_size=65)
    for m in range(0, 20):
        ctx.minute = m
        s.on_minute(ctx)
    assert ctx.opened == []


# ---------------------------------------------------------------- nifty_btst_option_buy (P63)
class BtstFakeCtx(FakeCtx):
    def entry_expiry(self):                          # same rule as Context.entry_expiry
        ex = self._exp
        return ex[1] if ex[0] == self.today and len(ex) > 1 else ex[0]


def _btst_chain():
    c = {(26000 + 50 * i, "CE"): max(0.5, 160 - 12 * i) for i in range(-6, 40)}       # 64 at +400
    c.update({(26000 - 50 * i, "PE"): max(0.5, 150 - 11 * i) for i in range(-6, 40)})  # 62 at -400
    return c


def _run(s, ctx, minutes):
    for m in minutes:
        ctx.minute = m
        s.on_minute(ctx)


def test_nifty_btst_option_buy_is_enabled_in_paper_and_registered(nep):
    config = importlib.import_module("config")
    engine = importlib.import_module("engine")
    assert config.DRY_RUN is True
    assert ("nifty_btst_option_buy", 65) in [(s.name, s.qty) for s in engine.build_strategies()]
    p = config.NIFTY_BTST_OPTION_BUY
    assert (p["target_premium"], p["min_premium"], p["max_premium"], p["trigger_mult"], p["sl_mult"]) == (62.5, 50.0, 75.0, 1.5, 0.5)


def test_nifty_btst_option_buy_arms_62_5_buys_plus50_and_exits_next_0925(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies").REGISTRY["nifty_btst_option_buy"]
    s = S(config.NIFTY_BTST_OPTION_BUY, lots=1, tag="T", lot_size=65)
    ctx = BtstFakeCtx(date(2026, 12, 7), [date(2026, 12, 8), date(2026, 12, 15)], 26010.0, _btst_chain())
    _run(s, ctx, range(0, 6))
    armed = ctx.st["nifty_btst_option_buy"]["armed"]
    assert (armed["CE"]["strike"], armed["CE"]["p0"], armed["CE"]["trigger"]) == (26400, 64.0, 96.0)
    assert (armed["PE"]["strike"], armed["PE"]["p0"]) == (25600, 62.0)
    assert armed["CE"]["expiry"] == "2026-12-08"
    ctx._chain[(25600, "PE")] = 93.5                         # PE close >= 1.5 x 62 = 93 -> BUY
    _run(s, ctx, [6])
    (leg,) = ctx.opened
    assert (leg.side, leg.opt, leg.strike, leg.sl) == ("BUY", "PE", 25600, 46.75)
    ctx._chain[(25600, "PE")] = 50.0
    _run(s, ctx, [200, 374])
    assert ctx.closed == []                                   # held overnight
    ctx.today = date(2026, 12, 8)                             # expiry day: exits 09:24 close
    _run(s, ctx, [0, 8, 9])
    assert ctx.closed == [("PE", "NEXT_DAY_0925", 9)]


def test_nifty_btst_option_buy_skips_out_of_band_and_stops_on_close(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies").REGISTRY["nifty_btst_option_buy"]
    s = S(config.NIFTY_BTST_OPTION_BUY, lots=1, tag="T", lot_size=65)
    chain = {(26300, "CE"): 80.0, (26350, "CE"): 78.0, (25700, "PE"): 60.0}         # CE nearest 62.5 is 78: out of band
    ctx = BtstFakeCtx(date(2026, 12, 8), [date(2026, 12, 8), date(2026, 12, 15)], 26000.0, chain)
    _run(s, ctx, range(0, 6))
    armed = ctx.st["nifty_btst_option_buy"]["armed"]
    assert list(armed) == ["PE"] and armed["PE"]["expiry"] == "2026-12-15"            # expiry day -> next weekly
    ctx._chain[(25700, "PE")] = 91.0
    _run(s, ctx, [30])
    ctx._chain[(25700, "PE")] = 45.5                          # close <= 0.5 x 91 -> stop, no re-entry
    _run(s, ctx, [31])
    ctx._chain[(25700, "PE")] = 120.0
    _run(s, ctx, [32, 33])
    assert ctx.closed == [("PE", "SL", 31)] and len(ctx.opened) == 1


# ---------------------------------------------------------------- daily P&L history = realised only
def _write_journal(journal, path, rows):
    import csv
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=journal.FIELDS)
        w.writeheader()
        for s, dt, n in rows:
            w.writerow(dict(strategy=s, exit_dt=dt, gross_rs=n + 50, charges_rs=50, net_rs=n))


def test_daily_pnl_history_gets_realised_not_open_mtm(nep, monkeypatch, tmp_path):
    config = importlib.import_module("config")
    monkeypatch.setattr(config, "JOURNAL_FILE", tmp_path / "journal.csv")
    journal = importlib.import_module("state.journal")
    _write_journal(journal, config.JOURNAL_FILE, [("st10", "2026-12-11 10:00:00", 9000.0),
                                                  ("stbt", "2026-12-11 15:20:00", 8516.0),
                                                  ("btst9", "2026-12-10 09:20:00", -300.0)])
    monitor = importlib.import_module("monitor")

    class Ctx:  # realised 17,516 + open overnight MTM 17,452 = the 34,968 the dashboard showed
        today = date(2026, 12, 11)
        day_pnl = 34968.0
        open_mtm = 17452.0
    monitor.attach(Ctx())
    sent = []
    monkeypatch.setattr(monitor, "report_daily_pnl", lambda *a, **k: sent.append(k))
    monitor._report_day()
    assert sent == [{"pnl": 17516.0, "trade_count": 2}]
    assert monitor._metrics() == 17452.0          # the live heartbeat (Live P&L) shows open positions only
    assert journal.trades_today(date(2026, 12, 12)) == 0


def test_backfill_daily_pnl_plans_realised_per_exit_date(nep, tmp_path):
    journal = importlib.import_module("state.journal")
    p = tmp_path / "journal.csv"
    _write_journal(journal, p, [("st10", "2026-12-11 10:00:00", 9000.0), ("stbt", "2026-12-11 15:20:00", 8516.0),
                                ("btst9", "2026-12-14 09:20:00", -300.0), ("old", "2026-11-01 09:20:00", 1.0)])
    bf = importlib.import_module("backfill_daily_pnl")
    assert bf.plan(str(p), "2026-12-11", "2026-12-14", False) == [("2026-12-11", 17516.0, 2), ("2026-12-14", -300.0, 1)]
    z = bf.plan(str(p), "2026-12-10", "2026-12-14", True)
    assert ("2026-12-10", 0.0, 0) in z and not any(d in ("2026-12-12", "2026-12-13") for d, _, _ in z)
    assert bf.main(["--journal", str(p), "--from", "2026-12-11"]) == 0   # dry run, no network


def test_feed_stale_guard_uses_rest_when_socket_is_quiet(nep, monkeypatch):
    """Angel's socket drops several times a day: a cached price must not be trusted once ticks stop."""
    config = importlib.import_module("config")
    feed = importlib.import_module("feed")
    calls = []

    class Conn:
        def ltpData(self, ex, sym, tok):
            calls.append(tok); return {"data": {"ltp": 111.5}}

        def getMarketData(self, mode, d):
            toks = list(d.values())[0]; calls.extend(toks)
            return {"data": {"fetched": [{"symbolToken": t, "ltp": 222.0} for t in toks]}}

    monkeypatch.setattr(config, "objconn", Conn(), raising=False)
    monkeypatch.setattr(config, "ltp", {"T1": 100.0, "T2": 200.0}, raising=False)
    monkeypatch.setattr(feed.time, "time", lambda: 1000.0)
    feed._last_tick = 998.0                                   # fresh (2 s): cache is used, no REST call
    assert feed.get_ltp("T1") == 100.0 and calls == []
    assert feed.snapshot(["T1", "T2"]) == {"T1": 100.0, "T2": 200.0} and calls == []
    feed._last_tick = 980.0                                   # 20 s without a tick: stale -> REST
    assert feed.feed_stale() is True
    assert feed.get_ltp("T1") == 111.5 and config.ltp["T1"] == 111.5 and calls == ["T1"]
    assert feed.snapshot(["T1", "T2"]) == {"T1": 222.0, "T2": 222.0} and config.ltp["T2"] == 222.0

    class Down:
        def ltpData(self, *a): raise RuntimeError("REST down")

    monkeypatch.setattr(config, "objconn", Down(), raising=False)
    assert feed.get_ltp("T1") == 222.0                        # REST failed too: last known (snapshot-refreshed) price, not None
    assert feed.get_ltp("UNKNOWN") is None


def test_ws_reconnect_backoff_and_stall_watchdog(nep):
    feed = importlib.import_module("feed")
    assert feed.next_delay(2.0, 3600) == 2.0                  # long-lived socket dropped: retry fast
    assert feed.next_delay(2.0, 10) == 4.0 and feed.next_delay(16.0, 5) == 30.0 and feed.next_delay(30.0, 5) == 30.0
    f = feed.should_force_reconnect
    assert f(1000, 990, 500, 0, True) is False                # ticked 10 s ago
    assert f(1000, 960, 500, 0, True) is True                 # open but silent 40 s in market hours
    assert f(1000, 960, 500, 0, False) is False               # outside market hours: silence is normal
    assert f(1000, 0, 980, 0, True) is False                  # just reconnected, first tick not due yet
    assert f(1000, 960, 500, 970, True) is False              # forced 30 s ago: wait
    assert f(1000, 960, 0, 0, True) is False                  # socket not up


def test_ws_connect_disables_library_retry_and_reconnects(nep, monkeypatch):
    import sys, types
    config = importlib.import_module("config")
    feed = importlib.import_module("feed")
    made = []

    class FakeWS:
        def __init__(self, *a, **k):
            made.append(k)

        def connect(self):
            return None                                       # drops at once

    mod = types.ModuleType("SmartApi.smartWebSocketV2"); mod.SmartWebSocketV2 = FakeWS
    monkeypatch.setitem(sys.modules, "SmartApi", types.ModuleType("SmartApi"))
    monkeypatch.setitem(sys.modules, "SmartApi.smartWebSocketV2", mod)
    monkeypatch.setattr(feed, "_watchdog", lambda: None)
    monkeypatch.setattr(config, "objconn", types.SimpleNamespace(getfeedToken=lambda: "ft"), raising=False)
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) >= 3:
            config.kill_switch = True

    monkeypatch.setattr(feed.time, "sleep", fake_sleep)
    monkeypatch.setattr(config, "kill_switch", False, raising=False)
    feed.connect()
    assert all(k.get("max_retry_attempt") == 0 for k in made) and len(made) == 3
    assert sleeps == [4.0, 8.0, 16.0]                         # quick repeated drops back off


def test_paper_orders_write_signal_vs_fill_rows(nep, monkeypatch, tmp_path):
    config = importlib.import_module("config")
    feed = importlib.import_module("feed")
    orders = importlib.import_module("broker.orders")
    lc = importlib.import_module("live_context")
    from context import Leg
    monkeypatch.setattr(config, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(feed, "get_ltp", lambda token, exchange=None, fallback_rest=True: 61.0)
    leg = Leg(strategy="st10", tag="NEP_ST10", expiry="2026-12-23", strike=25000, opt="PE", qty=65,
              symbol="NIFTY23DEC2625000PE", token="9")
    q, avg = orders.execute(leg.symbol, leg.token, leg.qty, leg.side, leg.tag)
    assert orders.last_exec() == (61.0, None)                  # LTP when sent; no latency on paper
    lc._log_fill(leg, "ENTRY", "SIGNAL", leg.side, avg, 60.9)
    lc._log_fill(leg, "EXIT", "BROKER_SL", "BUY", 92.0, 90.0, signal=90.0, latency=None)
    from trading.common import fill_log
    rows = fill_log.read(tmp_path / "fills.csv")
    assert rows[0]["strategy"] == "st10" and rows[0]["side"] == "SELL" and rows[0]["fill_px"] == "60.5"
    assert rows[0]["slip_pts"] == "0.5" and rows[0]["mode"] == "PAPER" and rows[0]["ref_px"] == "60.9"
    assert rows[1]["kind"] == "EXIT" and rows[1]["slip_pts"] == "2.0"


def test_open_bar_seen_from_the_first_seconds_needs_no_backfill(nep):
    """Feed connected before 09:15: the 09:15:00 first tick sees the open -> bar complete, no 09:16 getCandleData.
    A first tick mid-minute (late start / after an outage) still marks the minute for backfill."""
    from datetime import datetime
    feed = importlib.import_module("feed")
    t = datetime(2026, 12, 18, 9, 15, 0)
    feed._note_index_bar(25650.0, now=t)
    feed._note_index_bar(25660.0, now=t.replace(second=30))
    feed._note_index_bar(25655.0, now=t.replace(minute=16, second=0))
    assert feed.index_bars(t.date())[1] == set()
    feed._note_index_bar(25700.0, now=t.replace(minute=20, second=12))      # 4-min outage, back mid-minute
    assert feed.index_bars(t.date())[1] == {5}


def test_no_feed_gap_alarm_for_the_quiet_minutes_before_the_open(nep):
    from datetime import datetime
    feed = importlib.import_module("feed")
    assert not feed._gap_in_session(datetime(2026, 12, 18, 9, 13, 33).timestamp())   # pre-open lull -> no log
    assert feed._gap_in_session(datetime(2026, 12, 18, 11, 2, 0).timestamp())        # real mid-session gap -> log


# ---- P111-B delta12_dte2: DTE2 09:20 12-delta strangle, 25-delta stop, held to expiry 15:20 ----
def _bs_chain(mod, spot, T, iv=0.12):
    c = {}
    for k in range(int(spot) - 2000, int(spot) + 2050, 50):
        for opt, cp in (("CE", 1), ("PE", -1)):
            c[(k, opt)] = round(mod._black(spot, k, T, iv, cp)[0], 2)
    return c


def test_delta12_option_delta_inverts_black(nep):
    mod = importlib.import_module("strategies.delta12_dte2")
    T = mod.tau_years(2, 5)
    for k, cp in ((25600, 1), (24400, -1)):
        px, d1 = mod._black(25000.0, k, T, 0.13, cp)
        want = mod._ncdf(d1) if cp > 0 else 1 - mod._ncdf(d1)
        assert mod.option_delta(px, 25000.0, k, T, cp) == pytest.approx(want, abs=1e-4)
    assert mod.option_delta(0.01, 25000.0, 26000, T, 1) is None                 # below intrinsic + 0.05 -> no IV
    assert mod.tau_years(0, 375) == 0 and mod.tau_years(2, 5) == pytest.approx((750 + 370) / (375 * 252))


def test_delta12_dte2_enters_12_delta_stops_at_25_delta_and_exits_expiry_1520(nep):
    config = importlib.import_module("config")
    mod = importlib.import_module("strategies.delta12_dte2")
    assert config.STRATEGIES["delta12_dte2"]["enabled"] is True and config.DRY_RUN is True
    s = importlib.import_module("strategies").REGISTRY["delta12_dte2"](config.DELTA12_DTE2, lots=1, tag="T", lot_size=65)
    exp = date(2026, 12, 29)
    ctx = FakeCtx(date(2026, 12, 27), [exp], 25000.0, _bs_chain(mod, 25000.0, mod.tau_years(2, 5)))   # 2 days -> DTE2
    for m in range(0, 6):
        ctx.minute = m; s.on_minute(ctx)
    legs = {l.opt: l for l in ctx.opened}
    assert set(legs) == {"CE", "PE"} and legs["CE"].strike > 25000 > legs["PE"].strike
    for o, l in legs.items():
        assert abs(l.meta["entry_delta"] - 0.12) < 0.02 and l.sl is None and l.disaster_sl == pytest.approx(l.entry_price * 6)
    ctx.minute = 6; s.on_minute(ctx)
    assert ctx.closed == []
    k = legs["CE"].strike                                                          # rally to 100 below the CE strike
    ctx._spot = k - 100.0
    ctx._chain[(k, "CE")] = round(mod._black(ctx._spot, k, mod.tau_years(2, 7), 0.12, 1)[0], 2)
    kp = legs["PE"].strike
    ctx._chain[(kp, "PE")] = round(mod._black(ctx._spot, kp, mod.tau_years(2, 7), 0.12, -1)[0], 2)
    ctx.minute = 7; s.on_minute(ctx)
    assert ctx.closed == [("CE", "SL_DELTA", 7)]
    ctx.today = exp                                                                # expiry day: PE held to 15:20
    for m in (100, 364):
        ctx.minute = m; s.on_minute(ctx)
    assert len(ctx.closed) == 1
    ctx.minute = 365; s.on_minute(ctx)
    assert ctx.closed[-1] == ("PE", "TIME_EXPIRY_1520", 365) and len(ctx.opened) == 2


def test_delta12_dte2_no_entry_on_other_days(nep):
    config = importlib.import_module("config")
    mod = importlib.import_module("strategies.delta12_dte2")
    S = importlib.import_module("strategies").REGISTRY["delta12_dte2"]
    for today in (date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 24)):     # DTE1, DTE0, DTE5
        ctx = FakeCtx(today, [date(2026, 12, 29)], 25000.0, _bs_chain(mod, 25000.0, mod.tau_years(2, 5)))
        s = S(config.DELTA12_DTE2, lots=1, tag="T", lot_size=65)
        for m in range(0, 10):
            ctx.minute = m; s.on_minute(ctx)
        assert ctx.opened == []


# ---- P118/P122 ema_rocket: 15-min EMA10/25 cross -> ~Rs100 monthly CE, exit on cross-under, roll at 10 days ----
class RocketCtx(FakeCtx):
    """Expiry-aware chain + scripted 15-min spot bars for today and history."""

    def __init__(self, today, expiries, spot, chains, today_closes, hist_closes):
        super().__init__(today, expiries, spot, {})
        self.chains, self.today_closes, self.hist_closes = chains, today_closes, hist_closes
        self.opened_at = []

    def option(self, e, k, opt): return self.chains.get(e, {}).get((k, opt))
    def chain(self, e, opt, strikes): return {k: v for (k, o), v in self.chains.get(e, {}).items() if o == opt and k in strikes}
    def previous_session(self): return self.today - timedelta(days=1)

    def spot_bars(self, n):
        return [(j, c, c, c, c) for j, c in enumerate(self.today_closes) if min(j * n + n - 1, 374) <= self.minute]

    def spot_history_bars(self, n, days):
        return [("2026-01-01", j, c, c, c, c) for j, c in enumerate(self.hist_closes)]

    def open_leg(self, leg, reason):
        leg.entry_price = self.option(date.fromisoformat(leg.expiry), leg.strike, leg.opt)
        if leg.entry_price is None:
            return None
        from strategies.base import Strategy
        Strategy.set_stops(leg)
        self.opened.append(leg)
        self.opened_at.append((reason, self.minute))
        return leg


def _rocket_chain(spot, base=100.0):
    # CE premium falls 10 per 50 points OTM: the Rs100 strike sits 300 above the 25,000 spot
    return {(k, "CE"): round(max(1.0, base + (spot + 300 - k) / 5), 2) for k in range(int(spot) - 500, int(spot) + 2050, 50)}


def test_ema_rocket_helpers(nep):
    import pandas as pd
    mod = importlib.import_module("strategies.ema_rocket")
    ex = [date(2027, 1, 6), date(2027, 1, 20), date(2027, 1, 27), date(2027, 2, 3), date(2027, 2, 24)]
    assert mod.monthly_expiries(ex) == [date(2027, 1, 27), date(2027, 2, 24)]
    closes = [100, 102, 101, 105, 110, 108]
    e = None
    for c in closes:
        e = mod.ema_step(e, c, 10)
    want = pd.Series(closes).ewm(span=10, adjust=False).mean().iloc[-1]
    assert e == pytest.approx(want)


def test_ema_rocket_buys_monthly_100_call_on_cross_up_and_sells_on_cross_down(nep):
    config = importlib.import_module("config")
    mod = importlib.import_module("strategies.ema_rocket")
    S = importlib.import_module("strategies").REGISTRY["ema_rocket"]
    assert config.STRATEGIES["ema_rocket"]["enabled"] is True and config.DRY_RUN is True
    today = date(2027, 1, 4)
    weekly, monthly, nxt = date(2027, 1, 6), date(2027, 1, 27), date(2027, 2, 24)
    hist = [25500 - 10 * i for i in range(60)]                     # falling: EMA10 below EMA25
    closes = [24900 + 40 * j for j in range(25)]                   # rally today: crosses up
    ctx = RocketCtx(today, [weekly, monthly, nxt], 25000.0,
                    {weekly: _rocket_chain(25000, 60), monthly: _rocket_chain(25000), nxt: _rocket_chain(25000, 160)}, closes, hist)
    s = S(config.EMA_ROCKET, lots=1, tag="T", lot_size=65)
    ef = es = None
    for c in hist:
        ef, es = mod.ema_step(ef, c, 10), mod.ema_step(es, c, 25)
    cross = None
    for j, c in enumerate(closes):
        pf = ef - es
        ef, es = mod.ema_step(ef, c, 10), mod.ema_step(es, c, 25)
        if cross is None and ef - es > 0 >= pf:
            cross = j
    assert cross is not None and cross < 24
    for m in range(0, 375):                                       # the whole session (an unfinished day re-warms)
        ctx.minute = m
        s.on_minute(ctx)
    assert len(ctx.opened) == 1 and ctx.closed == []
    leg = ctx.opened[0]
    assert ctx.opened_at[0] == ("ENTRY_CROSS", cross * 15 + 14)     # acted on the cross bar's close
    assert leg.expiry == monthly.isoformat() and leg.strike == 25300 and leg.entry_price == 100.0
    assert leg.side == "BUY" and leg.sl is None and leg.disaster_sl is None and leg.qty == 65
    # next day: falling bars -> cross down -> sold at that bar's close
    ctx.today = date(2027, 1, 5)
    ctx.today_closes = [25800 - 60 * j for j in range(25)]
    for m in range(0, 375):
        ctx.minute = m
        s.on_minute(ctx)
        if ctx.closed:
            break
    assert ctx.closed[0][1] == "CROSS_DOWN" and len(ctx.opened) == 1


def test_ema_rocket_rolls_at_10_days_only_when_a_replacement_is_priced(nep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies").REGISTRY["ema_rocket"]
    held_exp, nxt = date(2027, 1, 27), date(2027, 2, 24)
    flat = [25000.0] * 25
    s = S(config.EMA_ROCKET, lots=1, tag="T", lot_size=65)
    ctx = RocketCtx(date(2027, 1, 18), [held_exp, nxt], 25000.0, {held_exp: _rocket_chain(25000)}, flat, flat * 3)  # 9 days left
    leg = s.new_leg(held_exp, 25300, "CE", None, None)
    leg.side = "BUY"
    ctx.open_leg(leg, "ENTRY_CROSS")
    ctx.opened_at.clear()
    ctx.minute = 0; s.on_minute(ctx)
    assert ctx.closed == []                                         # no Feb prices yet: keep holding
    ctx.chains[nxt] = _rocket_chain(25000)
    ctx.minute = 10; s.on_minute(ctx)
    assert ctx.closed == []                                         # retries only every 15 minutes
    ctx.minute = 15; s.on_minute(ctx)
    assert ctx.closed == [("CE", "ROLL_DTE10", 15)]
    assert ctx.opened[-1].expiry == nxt.isoformat() and ctx.opened_at[-1] == ("ROLL", 15)
    ctx.minute = 45; s.on_minute(ctx)
    assert len(ctx.closed) == 1                                     # once per day


def test_ema_rocket_cross_on_last_bar_is_acted_on_next_session(nep):
    config = importlib.import_module("config")
    mod = importlib.import_module("strategies.ema_rocket")
    S = importlib.import_module("strategies").REGISTRY["ema_rocket"]
    monthly = date(2027, 1, 27)
    hist = [25500 - 10 * i for i in range(60)]
    ef = es = None
    for c in hist:
        ef, es = mod.ema_step(ef, c, 10), mod.ema_step(es, c, 25)
    closes = [hist[-1]] * 24 + [hist[-1] + 2000]                  # only the 15:15 bar jumps
    ctx = RocketCtx(date(2027, 1, 4), [monthly], 25000.0, {monthly: _rocket_chain(25000)}, closes, hist)
    s = S(config.EMA_ROCKET, lots=1, tag="T", lot_size=65)
    for m in range(0, 375):
        ctx.minute = m; s.on_minute(ctx)
    assert ctx.opened == [] and ctx.st["ema_rocket"]["pending"]["act"] == "BUY"
    ctx.today = date(2027, 1, 5)
    ctx.today_closes = [hist[-1] + 2000] * 25
    ctx.minute = 0; s.on_minute(ctx)
    assert ctx.opened_at == [("ENTRY_NEXT_OPEN", 0)] and ctx.opened[0].expiry == monthly.isoformat()
