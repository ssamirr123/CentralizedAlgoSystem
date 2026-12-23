"""
Unit tests for trading/algos/SensexEdgePortfolio (no network, no broker, no data files).

SEP runs NiftyEdgePortfolio's engine with its own config and strategies, so every
test runs with a clean module cache and SEP's import order (SEP, then NEP).
"""
from __future__ import annotations

import importlib
import json
import sys
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

ALGOS = Path(__file__).resolve().parents[2] / "trading" / "algos"
SEP, NEP = ALGOS / "SensexEdgePortfolio", ALGOS / "NiftyEdgePortfolio"
_MODS = ("config", "context", "feed", "instruments", "engine", "live_context", "monitor", "connectapi", "log_setup",
         "strategies", "state", "broker", "risk", "replay", "_paths", "nep_config", "nep_strategy_base",
         "nep_btst_option_buy")


def _purge():
    for name in list(sys.modules):
        if name.split(".")[0] in _MODS:
            del sys.modules[name]


@pytest.fixture()
def sep(monkeypatch):
    monkeypatch.delenv("SEP_LIVE", raising=False)
    monkeypatch.setenv("NEP_LIVE", "true")          # NIFTY going live must NOT switch SEP live
    _purge()
    saved = list(sys.path)
    sys.path.insert(0, str(SEP))
    importlib.import_module("_paths").setup()
    try:
        yield
    finally:
        sys.path[:] = saved
        _purge()


def test_paper_by_default_and_independent_of_nep_live(sep):
    config = importlib.import_module("config")
    assert config.DRY_RUN is True
    assert Path(config.__file__).parent == SEP


def test_sensex_instrument_and_inherited_order_settings(sep):
    config = importlib.import_module("config")
    assert (config.INDEX_NAME, config.OPT_EXCH, config.INDEX_EXCH) == ("SENSEX", "BFO", "BSE")
    assert (config.STRIKE_STEP, config.LOT_SIZE, config.INDEX_WS_TYPE, config.OPT_WS_TYPE) == (100, 20, 3, 4)
    assert config.PRODUCT_TYPE == "CARRYFORWARD" and config.ORDER_MAX_RETRIES >= 1    # inherited from NEP
    assert config.RUNTIME_DIR.parent == SEP and config.STATE_FILE.parent.parent == SEP
    assert config.PEER_DAY_PNL_FILES == [NEP / "runtime" / "day_pnl.json"]
    feed = importlib.import_module("feed")
    assert feed._ws_types() == (3, 4)
    engine = importlib.import_module("engine")
    expected = [(n, c["lots"] * 20) for n, c in config.STRATEGIES.items() if c["enabled"]]
    assert [(s.name, s.qty) for s in engine.build_strategies()] == expected
    assert expected[:2] == [("strangle100_dte1", 20), ("btst150", 20)]


def test_bse_charges_use_the_bse_exchange_rate(sep):
    from context import charges
    # Rs100 x 20 sold on 3 Dec 2026: 20 + 0.0325% + SEBI + STT 0.15% + 18% GST
    prem = 2000.0
    ex = prem * 0.000325
    expected = 20 + ex + prem * 1e-6 + prem * 0.0015 + 0.18 * (20 + ex + prem * 1e-6)
    assert charges(100, 20, "SELL", date(2026, 12, 3)) == pytest.approx(expected)


class FakeCtx:
    def __init__(self, today, expiry, spot, chain):
        self.today, self._exp, self._spot, self._chain = today, expiry, spot, chain
        self.minute = 0
        self.opened, self.closed, self.st = [], [], {}

    def spot(self): return self._spot
    def option(self, e, k, opt): return self._chain.get((k, opt))
    def chain(self, e, opt, strikes): return {k: v for (k, o), v in self._chain.items() if o == opt and k in strikes}
    def liquid(self, e, k, opt): return True
    def nearest_expiry(self): return self._exp
    def trading_sessions_until(self, e): return (e - self.today).days
    def sstate(self, s): return self.st.setdefault(s, {})
    def save(self): pass
    def can_enter(self, s, lots): return True
    def log(self, m): pass
    def open_legs(self, s): return [l for l in self.opened if l.status == "OPEN"]

    def open_leg(self, leg, reason):
        from strategies.base import Strategy
        leg.entry_price = self.option(None, leg.strike, leg.opt)
        Strategy.set_stops(leg)
        self.opened.append(leg)
        return leg

    def close_leg(self, leg, reason):
        leg.status = "CLOSED"
        leg.exit_reason = reason
        self.closed.append((leg.opt, reason, self.minute))
        return True


def _chain():
    c = {(84000 + 100 * i, "CE"): max(1.0, 330 - 25 * i) for i in range(0, 30)}       # ... 105 at +900, 80 at +1000
    c.update({(84000 - 100 * i, "PE"): max(1.0, 300 - 22 * i) for i in range(0, 30)})  # ... 102 at -900
    return c


def _run(s, ctx, minutes):
    for m in minutes:
        ctx.minute = m
        s.on_minute(ctx)


def test_strangle100_enters_dte1_1315_nearest_100_and_stops_on_close(sep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies").REGISTRY["strangle100_dte1"]
    s = S(config.STRANGLE100_DTE1, lots=1, tag="T", lot_size=20)
    ctx = FakeCtx(date(2026, 12, 9), date(2026, 12, 10), 84030.0, _chain())       # Wed before a Thu expiry
    _run(s, ctx, range(230, 241))
    legs = {l.opt: l for l in ctx.opened}
    assert (legs["CE"].strike, legs["PE"].strike) == (84900, 83100)
    assert legs["CE"].entry_price == 105 and legs["CE"].sl == pytest.approx(157.5)
    ctx._chain[(84900, "CE")] = 160.0                                                # close above 1.5x -> SL
    _run(s, ctx, [241])
    assert ctx.closed == [("CE", "SL", 241)]
    ctx.today = date(2026, 12, 10)                                                   # expiry day: PE to 15:15
    _run(s, ctx, [100, 359])
    assert len(ctx.closed) == 1
    _run(s, ctx, [360])
    assert ctx.closed[-1] == ("PE", "TIME_EXPIRY_1515", 360)
    assert len(ctx.opened) == 2                                                       # no entry on expiry day


def test_strangle100_skips_far_premiums_and_non_dte1_days(sep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies").REGISTRY["strangle100_dte1"]
    far = {k: (v if v > 150 else 1.0) for k, v in _chain().items()}                 # nothing within 30% of 100
    ctx = FakeCtx(date(2026, 12, 9), date(2026, 12, 10), 84030.0, far)
    _run(S(config.STRANGLE100_DTE1, lots=1, tag="T", lot_size=20), ctx, range(230, 245))
    assert ctx.opened == []
    ctx = FakeCtx(date(2026, 12, 8), date(2026, 12, 10), 84030.0, _chain())       # DTE2
    _run(S(config.STRANGLE100_DTE1, lots=1, tag="T", lot_size=20), ctx, range(230, 245))
    assert ctx.opened == []


def test_straddle_variant_sells_atm_and_is_disabled(sep):
    config = importlib.import_module("config")
    assert config.STRATEGIES["straddle_dte1"]["enabled"] is False
    S = importlib.import_module("strategies").REGISTRY["straddle_dte1"]
    ctx = FakeCtx(date(2026, 12, 9), date(2026, 12, 10), 84030.0, _chain())
    _run(S(config.STRADDLE_DTE1, lots=1, tag="T", lot_size=20), ctx, range(238, 241))
    assert sorted((l.opt, l.strike) for l in ctx.opened) == [("CE", 84000), ("PE", 84000)]


def test_daily_loss_limit_counts_the_peer_algo(sep, tmp_path, monkeypatch):
    config = importlib.import_module("config")
    guard = importlib.import_module("risk.guard")
    peer = tmp_path / "nep_day_pnl.json"
    today = date(2026, 12, 9)
    peer.write_text(json.dumps({"algo": "NiftyEdgePortfolio", "day": today.isoformat(), "pnl": -20000, "ts": time.time()}))
    monkeypatch.setattr(config, "PEER_DAY_PNL_FILES", [peer])
    monkeypatch.setattr(config, "DAY_PNL_FILE", tmp_path / "sep_day_pnl.json")
    monkeypatch.setattr(config, "HALT_FILE", tmp_path / "HALTED")
    monkeypatch.setattr(guard.journal, "realised_today", lambda d: -6000.0)
    ctx = SimpleNamespace(today=today, st={"legs": {}, "equity": {"cum": 0.0, "peak": 0.0}}, block_new=False, day_pnl=0.0)
    monkeypatch.setattr(guard, "open_mtm", lambda c: 0.0)
    guard.after_minute(ctx)
    assert ctx.day_pnl == -6000.0 and ctx.block_new is True                        # -6k own + -20k NEP <= -25k
    pub = json.loads((tmp_path / "sep_day_pnl.json").read_text())
    assert pub["algo"] == "SensexEdgePortfolio" and pub["pnl"] == -6000.0
    peer.write_text(json.dumps({"day": "2026-12-08", "pnl": -20000, "ts": time.time()}))   # yesterday's file ignored
    ctx.block_new = False
    guard.after_minute(ctx)
    assert ctx.block_new is False


# ---------------------------------------------------------------- btst150 (P64)
class BtstCtx(FakeCtx):
    def entry_expiry(self):
        return self._exp if self._exp > self.today else self._exp2

    def __init__(self, *a, exp2=None, **k):
        super().__init__(*a, **k)
        self._exp2 = exp2


def _btst_chain():
    c = {(84000 + 100 * i, "CE"): max(1.0, 400 - 25 * i) for i in range(-10, 40)}     # 150 at +1000
    c.update({(84000 - 100 * i, "PE"): max(1.0, 380 - 23 * i) for i in range(-10, 40)})  # 150 at -1000
    return c


def test_btst150_arms_nearest_150_buys_on_plus50_close_and_exits_next_day_0925(sep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies").REGISTRY["btst150"]
    s = S(config.BTST150, lots=1, tag="T", lot_size=20)
    ctx = BtstCtx(date(2026, 12, 8), date(2026, 12, 10), 84010.0, _btst_chain())
    _run(s, ctx, range(0, 6))
    armed = ctx.st["btst150"]["armed"]
    assert (armed["CE"]["strike"], armed["CE"]["p0"], armed["CE"]["trigger"]) == (85000, 150.0, 225.0)
    assert armed["PE"]["strike"] == 83000 and armed["PE"]["p0"] == 150.0
    ctx._chain[(85000, "CE")] = 224.0                       # below +50%: no entry
    _run(s, ctx, [6])
    assert ctx.opened == []
    ctx._chain[(85000, "CE")] = 226.0                       # close above +50% -> BUY
    _run(s, ctx, [7])
    (leg,) = ctx.opened
    assert (leg.side, leg.opt, leg.strike, leg.sl) == ("BUY", "CE", 85000, 113.0)
    assert leg.disaster_sl == pytest.approx(226 * 0.35)
    ctx._chain[(85000, "CE")] = 120.0
    _run(s, ctx, [8, 300, 374])                             # above the stop: held overnight
    ctx._chain[(85000, "CE")] = 300.0                       # one entry per side per day
    _run(s, ctx, [100])
    assert len(ctx.opened) == 1 and ctx.closed == []
    ctx.today = date(2026, 12, 9)
    _run(s, ctx, [0, 8])
    assert ctx.closed == []
    _run(s, ctx, [9])
    assert ctx.closed == [("CE", "NEXT_DAY_0925", 9)]


def test_btst150_stop_on_close_skips_out_of_band_and_uses_next_expiry_on_expiry_day(sep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies").REGISTRY["btst150"]
    s = S(config.BTST150, lots=1, tag="T", lot_size=20)
    chain = {(84500, "CE"): 200.0, (84600, "CE"): 190.0, (83500, "PE"): 150.0}       # CE nearest 150 is 190: out of band
    ctx = BtstCtx(date(2026, 12, 10), date(2026, 12, 10), 84000.0, chain, exp2=date(2026, 12, 17))
    _run(s, ctx, range(0, 6))
    armed = ctx.st["btst150"]["armed"]
    assert list(armed) == ["PE"] and armed["PE"]["expiry"] == "2026-12-17"            # expiry day -> next weekly
    ctx._chain[(83500, "PE")] = 230.0
    _run(s, ctx, [6])
    (leg,) = ctx.opened
    assert leg.expiry == "2026-12-17"
    ctx._chain[(83500, "PE")] = 114.0                       # close <= 0.5 x 230 -> stop
    _run(s, ctx, [7])
    assert ctx.closed == [("PE", "SL", 7)]
    ctx._chain[(83500, "PE")] = 400.0                       # no re-entry after the stop
    _run(s, ctx, [8, 9, 10])
    assert len(ctx.opened) == 1


def test_btst150_no_entry_after_1525(sep):
    config = importlib.import_module("config")
    S = importlib.import_module("strategies").REGISTRY["btst150"]
    s = S(config.BTST150, lots=1, tag="T", lot_size=20)
    ctx = BtstCtx(date(2026, 12, 8), date(2026, 12, 10), 84010.0, _btst_chain())
    _run(s, ctx, range(0, 6))
    ctx._chain[(85000, "CE")] = 300.0
    _run(s, ctx, [371, 374])
    assert ctx.opened == []


# ---- P104 late_straddle: expiry-day 12:00 ATM straddle, 80% SL, other leg to cost, exit 15:20 ----
def _late(sep_cfg):
    S = importlib.import_module("strategies").REGISTRY["late_straddle"]
    return S(sep_cfg.LATE_STRADDLE, lots=1, tag="T", lot_size=20)


def test_late_straddle_enters_expiry_1200_atm_and_moves_other_leg_to_cost(sep):
    config = importlib.import_module("config")
    assert config.STRATEGIES["late_straddle"]["enabled"] is True and config.DRY_RUN is True
    s = _late(config)
    ctx = FakeCtx(date(2026, 12, 10), date(2026, 12, 10), 84030.0, {(84000, "CE"): 130.0, (84000, "PE"): 100.0})
    _run(s, ctx, range(150, 166))
    legs = {l.opt: l for l in ctx.opened}
    assert sorted((l.opt, l.strike) for l in ctx.opened) == [("CE", 84000), ("PE", 84000)]
    assert legs["CE"].sl == pytest.approx(234.0) and legs["PE"].sl == pytest.approx(180.0)
    ctx._chain[(84000, "CE")] = 240.0                                              # close above 1.8x -> SL
    _run(s, ctx, [200])
    assert ctx.closed == [("CE", "SL", 200)] and legs["PE"].sl == pytest.approx(100.0)   # PE stop to cost
    ctx._chain[(84000, "PE")] = 101.0
    _run(s, ctx, [201])
    assert ctx.closed[-1] == ("PE", "SL_COST", 201)
    _run(s, ctx, range(202, 366))
    assert len(ctx.opened) == 2                                                    # one entry per expiry


def test_late_straddle_time_exit_1520_and_no_entry_off_expiry(sep):
    config = importlib.import_module("config")
    s = _late(config)
    ctx = FakeCtx(date(2026, 12, 10), date(2026, 12, 10), 84030.0, {(84000, "CE"): 130.0, (84000, "PE"): 100.0})
    _run(s, ctx, [165, 300, 364])
    assert ctx.closed == []
    _run(s, ctx, [365])
    assert sorted(c[:2] for c in ctx.closed) == [("CE", "TIME_1520"), ("PE", "TIME_1520")]
    ctx2 = FakeCtx(date(2026, 12, 9), date(2026, 12, 10), 84030.0, {(84000, "CE"): 130.0, (84000, "PE"): 100.0})
    _run(_late(config), ctx2, range(160, 170))
    assert ctx2.opened == []                                                       # DTE1: no entry
