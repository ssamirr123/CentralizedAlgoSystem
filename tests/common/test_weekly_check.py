"""Weekly paper-vs-backtest check on a fake algos folder (17 Dec 2026 closed P&L)."""
from __future__ import annotations

import csv
import json
from datetime import date

from trading.weekly_check import check

NEP_CFG = '''LOT_SIZE = 65
STRATEGIES = {
    "btst9": {"enabled": True, "lots": 2, "tag": "NEP_BTST9"},
    "stbt": {"enabled": True, "lots": 1, "tag": "NEP_STBT"},
    "upsurge_pe": {"enabled": True, "lots": 1, "tag": "NEP_UPPE"},
    "st10": {"enabled": True, "lots": 1, "tag": "NEP_ST10"},
    "old": {"enabled": False, "lots": 1, "tag": "X"},
}
'''
BASE = {"sleeves": {
    "NiftyEdgePortfolio/btst9": {"p10": -2889, "p50": 769, "p90": 3868, "min": -9373, "mean": 500, "trades_mean": 2.5, "trades_p90": 4, "mdd": -21438},
    "NiftyEdgePortfolio/stbt": {"p10": -9463, "p50": 2448, "p90": 17079, "min": -30781, "mean": 900, "trades_mean": 4.0, "trades_p90": 7, "mdd": -61430},
    "NiftyEdgePortfolio/upsurge_pe": {"p10": 0, "p50": 0, "p90": 0, "min": -3000, "mean": 50, "trades_mean": 0.2, "trades_p90": 0, "mdd": -15026},
    "NiftyEdgePortfolio/st10": {"p10": -9459, "p50": 2621, "p90": 12696, "min": -30704, "mean": 900, "trades_mean": 5.7, "trades_p90": 9, "mdd": -85256},
    "MCX_Gold_Trend/gold_trend": {"p10": -8963, "p50": 0, "p90": 16905, "min": -39552, "mean": 300, "trades_mean": 2.0, "trades_p90": 4, "mdd": -112947},
}}
J = ["strategy", "tag", "entry_dt", "exit_dt", "expiry", "strike", "opt", "qty", "entry", "exit", "reason", "gross_rs", "charges_rs", "net_rs", "mode"]


def _setup(tmp_path):
    algos = tmp_path / "algos"
    nep = algos / "NiftyEdgePortfolio"; (nep / "runtime").mkdir(parents=True); (nep / "logs" / "2026-12-17").mkdir(parents=True)
    (nep / "config.py").write_text(NEP_CFG)
    rows = [("btst9", "2026-12-16 15:20:00", "2026-12-17 09:20:00", 25900, "CE", 2650),
            ("stbt", "2026-12-17 10:05:00", "2026-12-17 15:15:00", 26100, "PE", 8425),
            ("upsurge_pe", "2026-12-17 09:20:00", "2026-12-17 15:15:00", 25850, "PE", -10451),
            ("btst9", "2026-12-01 15:20:00", "2026-12-02 09:20:00", 25800, "PE", 900)]      # earlier week
    with open(nep / "runtime" / "journal.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=J); w.writeheader()
        for s, e, x, k, o, n in rows:
            w.writerow(dict(strategy=s, entry_dt=e, exit_dt=x, strike=k, opt=o, net_rs=n, mode="PAPER",
                            qty=195 if s == "upsurge_pe" else 65 * (2 if s == "btst9" else 1)))
    from trading.common import fill_log
    fill_log.record(nep / "runtime", "NiftyEdgePortfolio", "PAPER", "stbt", "ENTRY", "BREAKOUT", "S", "SELL", 65, 120.0, 119.5,
                    ref_px=121.0, ts="2026-12-17 10:05:01")
    (nep / "logs" / "2026-12-17" / "app.log").write_text(
        "[09:00:01] [STARTUP] NiftyEdgePortfolio | DRY_RUN=True | strategies=[]\n[15:31:00] [STARTUP] STRATEGY STOPPED\n"
        "[15:31:20] [STARTUP] SHUTTING DOWN - engine finished for the day\n[09:16:02] [API RETRY] getCandleData 1/3: Access rate exceeded\n"
        "[12:27:03] [WS ERROR] Connection closed\n[12:27:05] [WS] feed gap 7s\n[13:00:00] [ERROR] [st10] ENTRY FAILED X (y)\n")
    gold = algos / "MCX_Gold_Trend"; gold.mkdir(parents=True); (gold / "config.py").write_text("LOTS = 1\n")
    bp = tmp_path / "baseline.json"; bp.write_text(json.dumps(BASE))
    return algos, bp


def test_sleeves_read_enabled_lots_without_importing(tmp_path):
    algos, _ = _setup(tmp_path)
    assert check.sleeves(algos) == {"NiftyEdgePortfolio/btst9": 2, "NiftyEdgePortfolio/stbt": 1,
                                    "NiftyEdgePortfolio/upsurge_pe": 1, "NiftyEdgePortfolio/st10": 1,
                                    "MCX_Gold_Trend/gold_trend": 1}


def test_week_report_statuses_fills_and_health(tmp_path):
    algos, bp = _setup(tmp_path)
    text, r = check.run(date(2026, 12, 18), algos, bp, tmp_path / "state.json")
    s = r["sleeves"]
    assert s["NiftyEdgePortfolio/btst9"]["net"] == 2650 and s["NiftyEdgePortfolio/btst9"]["status"] == "GREEN"
    assert s["NiftyEdgePortfolio/upsurge_pe"]["status"] == "RED"          # -10.5k < worst week -3k x 3 lots (traded size)
    assert s["NiftyEdgePortfolio/upsurge_pe"]["note"].startswith("traded at 3 lots, now 1")
    assert s["NiftyEdgePortfolio/st10"]["status"] == "AMBER"              # no trades in a full week
    assert s["MCX_Gold_Trend/gold_trend"]["status"] == "INFO"             # no journal here
    assert "0.50" in text and "1.00" in text                              # stbt slip 0.5 pt, drift 1.0 pt (sold 120 vs rule 121)
    h = r["health"]["NiftyEdgePortfolio"]
    assert h["starts"] == 1 and h["access_rate"] == 1 and h["ws_drops"] == 1 and h["feed_gaps"] == 1 and h["entry_failed"] == 1
    assert "failed orders on: 2026-12-17" in text and r["actions"] == []


def test_red_streak_triggers_cut_then_pause(tmp_path):
    algos, bp = _setup(tmp_path)
    st = tmp_path / "state.json"
    st.write_text(json.dumps({"weeks": {"2026-12-04": {"NiftyEdgePortfolio/upsurge_pe": "RED"},
                                        "2026-12-11": {"NiftyEdgePortfolio/upsurge_pe": "RED"}}}))
    _, r = check.run(date(2026, 12, 18), algos, bp, st)
    assert r["sleeves"]["NiftyEdgePortfolio/upsurge_pe"]["red_streak"] == 3
    assert any("upsurge_pe: 3 RED weeks" in a and "PAUSE" in a for a in r["actions"])
    st.write_text(json.dumps({"weeks": {"2026-12-11": {"NiftyEdgePortfolio/upsurge_pe": "RED"}}}))
    _, r = check.run(date(2026, 12, 18), algos, bp, st)
    assert any("2 RED weeks" in a and "1 lot" in a for a in r["actions"])


def test_mid_week_run_does_not_cry_missed_signals(tmp_path):
    algos, bp = _setup(tmp_path)
    _, r = check.run(date(2026, 12, 15), algos, bp, None)                # Tuesday: 2 of 5 days
    assert r["sleeves"]["NiftyEdgePortfolio/st10"]["status"] == "AMBER"  # 5.7 x 0.4 = 2.3 expected
    assert r["sleeves"]["NiftyEdgePortfolio/stbt"]["status"] == "AMBER"  # 4.0 x 0.4 = 1.6
    _, r = check.run(date(2026, 12, 14), algos, bp, None)                # Monday: 1 of 5 days
    assert r["sleeves"]["NiftyEdgePortfolio/stbt"]["status"] == "GREEN"


def test_replay_match_finds_missed_and_extra(tmp_path):
    algos, bp = _setup(tmp_path)
    rep = tmp_path / "rep.csv"
    rep.write_text("strategy,entry_date,entry_time,exit_date,exit_time,expiry,strike,leg,entry,exit,why\n"
                   "stbt,2026-12-17,10:05,2026-12-17,15:15,2026-12-23,26100,PE,120,100,TIME\n"
                   "st10,2026-12-15,09:30,2026-12-15,11:00,2026-12-16,25900,CE,90,80,FLIP\n")
    text, r = check.run(date(2026, 12, 18), algos, bp, None, {"NEP": rep})
    assert r["replay"]["NEP"] == {"matched": 1, "missed": 1, "extra": 2}   # st10 missed; btst9 + upsurge_pe not in replay
    assert "missed: st10 2026-12-15 25900CE" in text


def test_week_is_judged_at_the_lots_actually_traded(tmp_path):
    algos, bp = _setup(tmp_path)
    b = json.loads(bp.read_text()); b["sleeves"]["NiftyEdgePortfolio/upsurge_pe"]["min"] = -6227; bp.write_text(json.dumps(b))
    _, r = check.run(date(2026, 12, 18), algos, bp, None)
    s = r["sleeves"]["NiftyEdgePortfolio/upsurge_pe"]
    assert s["lots"] == 1 and s["status"] == "AMBER"       # -10,451 vs worst -6,227 x 3 lots traded: bad, not RED
