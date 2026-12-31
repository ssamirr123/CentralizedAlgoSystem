"""Daily Telegram summary + report routing + log-forwarding switch."""
from __future__ import annotations

import json
from datetime import date

from trading.weekly_check import check, daily
from tests.common.test_weekly_check import _setup


def test_daily_report_today_week_open_legs_and_health(tmp_path):
    algos, _ = _setup(tmp_path)
    (algos / "NiftyEdgePortfolio" / "runtime" / "state.json").write_text(json.dumps({"legs": [
        {"status": "OPEN", "strategy": "st10", "side": "SELL", "symbol": "NIFTY22DEC2625650PE", "qty": 65, "entry_price": 136.2},
        {"status": "CLOSED", "strategy": "stbt", "symbol": "X", "qty": 65}]}))
    text, r = daily.report(date(2026, 12, 17), algos)
    assert r["sleeves"]["NiftyEdgePortfolio/upsurge_pe"]["today"] == -10451
    assert r["total_today"] == 2650 + 8425 - 10451 and r["total_week"] == r["total_today"]
    assert "NEP st10: SELL NIFTY22DEC2625650PE x65 @ 136.2" in text and "OPEN LEGS (1)" in text
    assert r["health"]["NiftyEdgePortfolio"]["entry_failed"] == 1 and "! NEP" in text
    assert "FILLS" in text


def test_reports_can_go_to_a_separate_bot_or_chat(monkeypatch):
    monkeypatch.setattr(check, "_env", lambda n: {"TELEGRAM_BOT_TOKEN": "algo", "TELEGRAM_CHAT_ID": "1",
                                                  "TELEGRAM_REPORT_CHAT_ID": "2"}.get(n, ""))
    assert check._report_target() == ("algo", "2")
    monkeypatch.setattr(check, "_env", lambda n: "")
    assert check.send_telegram("x") is False


def test_daily_and_weekly_reports_use_their_own_bots(monkeypatch):
    env = {"TELEGRAM_BOT_TOKEN": "algo", "TELEGRAM_CHAT_ID": "1", "TELEGRAM_REPORT_BOT_TOKEN": "rep", "TELEGRAM_REPORT_CHAT_ID": "2"}
    monkeypatch.setattr(check, "_env", lambda n: env.get(n, ""))
    assert check._report_target("daily") == check._report_target("weekly") == ("rep", "2")   # old single-bot setup unchanged
    env.update({"TELEGRAM_WEEKLY_BOT_TOKEN": "wk", "TELEGRAM_WEEKLY_CHAT_ID": "3",
                "TELEGRAM_DAILY_BOT_TOKEN": "dy", "TELEGRAM_DAILY_CHAT_ID": "4"})
    assert check._report_target("weekly") == ("wk", "3")
    assert check._report_target("daily") == ("dy", "4")
    sent = []
    monkeypatch.setattr(check, "send_telegram", lambda text, kind="weekly": sent.append(kind) or True)
    monkeypatch.setattr(daily, "send_telegram", lambda text, kind="weekly": sent.append(kind) or True)
    import inspect
    assert 'kind="daily"' in inspect.getsource(daily.main) and 'kind="weekly"' in inspect.getsource(check.main)


def test_log_lines_go_to_telegram_only_when_switched_on(monkeypatch):
    import importlib, sys
    from pathlib import Path
    nep = Path(__file__).resolve().parents[2] / "trading" / "algos" / "NiftyEdgePortfolio"
    sys.path.insert(0, str(nep))
    try:
        for m in ("config", "log_setup"):
            sys.modules.pop(m, None)
        cfg = importlib.import_module("config"); ls = importlib.import_module("log_setup")
        monkeypatch.setattr(cfg, "telegram_enabled", True); monkeypatch.setattr(cfg, "telegram_bot_token", "t")
        monkeypatch.setattr(cfg, "telegram_chat_id", "1")
        monkeypatch.delenv("TELEGRAM_FORWARD_LOGS", raising=False)
        assert ls._tg_config() is None
        monkeypatch.setenv("TELEGRAM_FORWARD_LOGS", "true")
        assert ls._tg_config() == ("t", "1")
    finally:
        sys.path.remove(str(nep))
        for m in ("config", "log_setup"):
            sys.modules.pop(m, None)


# ---- Google Sheet push (gsheet.py) ----
class _Resp:
    def __init__(self, j): self._j = j
    def json(self): return self._j


def test_gsheet_payload_one_row_per_day_and_push(tmp_path):
    from trading.weekly_check import gsheet
    algos, _ = _setup(tmp_path)
    _, res = daily.report(date(2026, 12, 17), algos)
    p = gsheet.payload(res)
    assert p["date"] == "2026-12-17" and p["total"] == res["total_today"]
    assert p["values"]["NEP upsurge_pe"] == -10451 and "token" not in p
    assert all(" " in k for k in p["values"])                                     # "NEP st10" style labels
    sent = []
    ok = gsheet.push(res, url="https://example/exec", token="t0k", post=lambda u, json, **kw: sent.append((u, json)) or _Resp({"ok": True, "row": 5}))
    assert ok and sent[0][0] == "https://example/exec" and sent[0][1]["token"] == "t0k" and sent[0][1]["date"] == "2026-12-17"


def test_gsheet_skips_when_not_configured_and_reports_errors_without_secrets(monkeypatch, capsys):
    from trading.weekly_check import gsheet
    res = {"day": "2026-12-17", "total_today": 0, "sleeves": {}}
    monkeypatch.setattr(gsheet, "_env", lambda n: "")
    assert gsheet.push(res) is False
    assert gsheet.push(res, url="https://example/exec", token="secret", post=lambda *a, **k: _Resp({"ok": False, "error": "bad token"})) is False
    def boom(*a, **k): raise ConnectionError("https://example/exec?secret")
    assert gsheet.push(res, url="https://example/exec", token="secret", post=boom) is False
    out = capsys.readouterr().out
    assert "bad token" in out and "ConnectionError" in out and "secret" not in out and "example" not in out


def test_single_algo_extra_strategies_from_journal_are_reported(tmp_path):
    algos, _ = _setup(tmp_path)
    j = algos / "MCX_Gold_Trend" / "runtime" / "journal.csv"
    j.parent.mkdir(parents=True, exist_ok=True)
    j.write_text("strategy,symbol,dir,qty,entry_dt,entry,exit_dt,exit,why,gross_rs,charges_rs,net_rs\n"
                 "silver_trend,SILVERM,1,5,2026-12-17T10:00,150000,2026-12-17T23:29,151000,EOW,5000,150,4850\n")
    assert check.sleeves(algos)["MCX_Gold_Trend/silver_trend"] == 1
    _, res = daily.report(date(2026, 12, 17), algos)
    assert res["sleeves"]["MCX_Gold_Trend/silver_trend"]["today"] == 4850


def test_open_legs_reads_mcx_multi_instrument_state(tmp_path):
    rt = tmp_path / "MCX_Gold_Trend" / "runtime"; rt.mkdir(parents=True)
    (rt / "state.json").write_text(json.dumps({"day": "2026-12-23", "legs": {
        "gold": {"contract": "GOLDM05JAN27FUT", "pend": None, "pos": {"dir": -1, "entry": 123000.0, "stop": 123800.0}},
        "silver": {"contract": "SILVERM26FEB27FUT", "pend": None, "pos": None}}}))
    assert daily.open_legs(tmp_path, "MCX_Gold_Trend") == ["GOLD gold: SELL GOLDM05JAN27FUT @ 123000.0 stop 123800.0"]
    (rt / "state.json").write_text(json.dumps({"day": "2026-12-22", "contract": "GOLDM05JAN27FUT", "pend": None,
                                               "pos": {"dir": 1, "entry": 122000.0, "stop": 121500.0}}))      # old format
    assert daily.open_legs(tmp_path, "MCX_Gold_Trend") == ["GOLD gold: BUY GOLDM05JAN27FUT @ 122000.0 stop 121500.0"]
    (rt / "state.json").write_text(json.dumps({"legs": ["junk", {"status": "OPEN", "strategy": "s", "symbol": "X", "qty": 1, "entry_price": 2}]}))
    assert daily.open_legs(tmp_path, "MCX_Gold_Trend") == ["GOLD s: SELL X x1 @ 2"]


def test_silver_column_from_day_one_and_no_portfolio_columns(tmp_path):
    from trading.weekly_check import gsheet
    algos, _ = _setup(tmp_path)
    cfg = algos / "MCX_Gold_Trend" / "config.py"; cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text((cfg.read_text() if cfg.exists() else "LOTS = 1\n") + '\nX = dict(strategy="silver_trend")\n')
    assert check.sleeves(algos)["MCX_Gold_Trend/silver_trend"] == 1
    _, res = daily.report(date(2026, 12, 17), algos)
    p = gsheet.payload(res)
    assert "GOLD silver_trend" in p["values"] and not any("momentum" in k for k in p["values"])
    assert p["total"] == res["total_today"]


def test_gold_straddle_in_daily_report_sheet_weekly_and_open_legs(tmp_path):
    """MCX_Gold_Straddle (Dec 2026): own journal (2 legs per evening, qty = lots x MULT), sheet column 'GSTR gold_straddle',
    open legs from its {"book": {"legs": [...]}} state, weekly check judged against the M14 A baseline."""
    from trading.weekly_check import gsheet
    algos, _ = _setup(tmp_path)
    gs = algos / "MCX_Gold_Straddle"; (gs / "runtime").mkdir(parents=True)
    (gs / "config.py").write_text("MULT = 10\nLOTS = 1\n")
    assert check.sleeves(algos)["MCX_Gold_Straddle/gold_straddle"] == 1                  # column from day one
    assert check.lot_units(algos)["MCX_Gold_Straddle"] == 10.0
    (gs / "runtime" / "journal.csv").write_text(
        "strategy,symbol,opt,strike,qty,entry_dt,entry,entry_bid,entry_ask,exit_dt,exit,exit_bid,exit_ask,why,gross_rs,charges_rs,net_rs,"
        "gross_quotes_rs,net_quotes_rs,spread_cost_rs\n"
        "gold_straddle,GOLDM29DEC26132000CE,CE,132000,10,2026-12-17T17:31:00,1400,1397,1403,2026-12-17T19:05:02,2420,2417,2423,SL,-10200,60,-10260,-10260,-10320,60\n"
        "gold_straddle,GOLDM29DEC26132000PE,PE,132000,10,2026-12-17T17:31:00,1380,1377,1383,2026-12-17T23:29:30,300,298,302,TIME_2329,10800,56,10744,10750,10694,50\n")
    _, res = daily.report(date(2026, 12, 17), algos)
    assert res["sleeves"]["MCX_Gold_Straddle/gold_straddle"] == {"legs": 2, "today": 484.0, "week": 484.0}
    assert gsheet.payload(res)["values"]["GSTR gold_straddle"] == 484.0
    (gs / "runtime" / "state.json").write_text(json.dumps({"day": "2026-12-18", "book": {"entered": True, "skip_reason": None, "legs": [
        {"opt": "CE", "symbol": "GOLDM29DEC26132100CE", "qty": 10, "entry": 1390.0, "sl": 2397.75, "open": True},
        {"opt": "PE", "symbol": "GOLDM29DEC26132100PE", "qty": 10, "entry": 1385.0, "sl": 2389.13, "open": False}]}}))
    assert daily.open_legs(algos, "MCX_Gold_Straddle") == ["GSTR gold_straddle: SELL GOLDM29DEC26132100CE x10 @ 1390.0 SL 2397.75"]
    assert check.SHORT["MCX_Gold_Straddle"] == "GSTR" and len(set(check.SHORT.values())) == len(check.SHORT)
    base = json.load(open(check.BASELINE))["sleeves"]["MCX_Gold_Straddle/gold_straddle"]
    assert base["trades_p90"] == 10.0 and base["mdd"] < 0


def test_tcc_rows_match_the_daily_report_and_push_sends_history_rows(tmp_path, monkeypatch):
    algos, _ = _setup(tmp_path)
    day = date(2026, 12, 17)
    _, r = daily.report(day, algos)
    rows = daily.tcc_rows(day, algos)
    nep = {x["name"]: x for x in rows["NiftyEdgePortfolio"]}
    for key, sl in r["sleeves"].items():                     # same numbers as Telegram / the Sheet
        algo, strat = key.split("/")
        got = {x["name"]: x for x in rows.get(algo, [])}[strat]
        assert got["realised"] == sl["today"] and got["trades"] == sl["legs"]
    assert nep["upsurge_pe"]["realised"] == -10451
    sent = []
    import trading.common.reporting as rep
    monkeypatch.setattr(rep, "report_strategy_pnl", lambda *a, **k: sent.append((a[2], k["history"], k["for_date"])) or True)
    monkeypatch.setattr(daily, "_env", lambda n: {"API_BASE_URL": "http://x", "CONTROL_API_KEY": "k", "SERVER_NAME": "s"}.get(n, ""))
    assert daily.push_tcc(day, algos) == len(rows)
    assert ("NiftyEdgePortfolio", True, day) in sent
    monkeypatch.setattr(daily, "_env", lambda n: "")
    assert daily.push_tcc(day, algos) == 0                   # no API settings: nothing sent, no crash
