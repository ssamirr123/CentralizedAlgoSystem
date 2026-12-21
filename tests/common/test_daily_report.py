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
