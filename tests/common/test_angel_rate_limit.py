"""Shared Angel pacing: calls of one kind are spaced GAP apart, also across processes."""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from trading.common import angel_rate_limit as arl

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(arl.fcntl is None, reason="no fcntl (Windows)")
def test_same_process_calls_are_spaced(monkeypatch, tmp_path):
    monkeypatch.setenv("ANGEL_RATE_DIR", str(tmp_path)); monkeypatch.setitem(arl.GAP, "history", 0.3)
    t0 = time.time()
    assert arl.wait("history") == 0.0               # first call: no waiting
    slept = arl.wait("history")
    assert 0.2 < slept <= 0.31 and time.time() - t0 >= 0.29
    assert arl.wait("quote") < 0.36                 # another kind has its own clock


@pytest.mark.skipif(arl.fcntl is None, reason="no fcntl (Windows)")
def test_three_processes_take_turns(tmp_path):
    code = ("import sys; sys.path.insert(0, %r); from trading.common import angel_rate_limit as a; "
            "a.GAP['history'] = 0.4; a.wait('history')") % str(ROOT)
    env = {"ANGEL_RATE_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}
    t0 = time.time()
    ps = [subprocess.Popen([sys.executable, "-c", code], env=env) for _ in range(3)]
    assert all(p.wait(timeout=20) == 0 for p in ps)
    assert time.time() - t0 >= 0.75                 # 3 calls -> at least 2 gaps of 0.4 s between them


def test_never_blocks_when_locking_fails(monkeypatch):
    monkeypatch.setenv("ANGEL_RATE_DIR", "/proc/definitely/not/writable")
    assert arl.wait("history") == 0.0
