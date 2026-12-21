"""Stale PID file + PID reuse after reboot must not look like 'already running'."""
from trading.common.utils import pid_belongs_to_algo


def _proc(tmp_path, pid, cmdline: bytes):
    d = tmp_path / str(pid)
    d.mkdir()
    (d / "cmdline").write_bytes(cmdline)


def test_matching_cmdline_belongs(tmp_path):
    _proc(tmp_path, 10, b"/venv/bin/python3\x00/app/trading/algos/MCX_Gold_Trend/main.py\x00")
    assert pid_belongs_to_algo(10, "MCX_Gold_Trend", proc_root=str(tmp_path))


def test_reused_pid_of_other_process_does_not_belong(tmp_path):
    _proc(tmp_path, 3104, b"/usr/sbin/chronyd\x00-F\x002\x00")
    assert not pid_belongs_to_algo(3104, "MCX_Gold_Trend", proc_root=str(tmp_path))


def test_unreadable_cmdline_falls_back_to_true(tmp_path):
    assert pid_belongs_to_algo(999, "MCX_Gold_Trend", proc_root=str(tmp_path))
