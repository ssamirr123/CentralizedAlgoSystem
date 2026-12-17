"""Signal-vs-fill log: slippage sign, CSV round trip, never raises."""
from __future__ import annotations

from trading.common import fill_log


def test_slippage_is_positive_when_adverse():
    assert fill_log.slippage("BUY", 100.0, 100.5) == 0.5       # paid more
    assert fill_log.slippage("SELL", 100.0, 99.5) == 0.5       # got less
    assert fill_log.slippage("SELL", 100.0, 100.4) == -0.4     # price improvement
    assert fill_log.slippage("BUY", None, 100.0) is None


def test_record_and_read_back(tmp_path):
    fill_log.record(tmp_path, "NEP", "PAPER", "st10", "ENTRY", "SIGNAL", "SYM", "SELL", 65, 61.0, 60.5, ref_px=60.8,
                    ts="2026-12-15 09:20:01")
    fill_log.record(tmp_path, "NEP", "LIVE", "st10", "EXIT", "SL", "SYM", "BUY", 65, 80.0, 81.0, latency_ms=850,
                    ts="2026-12-16 10:00:00")
    rows = fill_log.read(tmp_path / "fills.csv")
    assert [r["kind"] for r in rows] == ["ENTRY", "EXIT"]
    assert rows[0]["slip_pts"] == "0.5" and rows[0]["slip_rs"] == "32.5" and rows[0]["latency_ms"] == ""
    assert rows[1]["latency_ms"] == "850" and rows[1]["slip_pts"] == "1.0"
    assert [r["kind"] for r in fill_log.read(tmp_path / "fills.csv", frm="2026-12-16")] == ["EXIT"]


def test_record_never_raises(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")                                     # runtime dir path is a file -> write fails
    assert fill_log.record(blocker, "A", "PAPER", "s", "ENTRY", "", "SYM", "BUY", 1, 1.0, 1.0) is None
