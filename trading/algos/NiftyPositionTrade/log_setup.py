"""Timestamped stdout/stderr tee to logs/<YYYY-MM-DD>/app.log (same layout as NEP and MCX_Gold_Trend)."""
import os
import sys
from datetime import datetime

import config


class _Tee:
    def __init__(self, stream):
        self.stream = stream; self.day = None; self.fh = None; self.bol = True

    def _file(self):
        d = datetime.now().strftime("%Y-%m-%d")
        if d != self.day:
            if self.fh: self.fh.close()
            os.makedirs(os.path.join(config.LOG_DIR, d), exist_ok=True)
            self.fh = open(os.path.join(config.LOG_DIR, d, "app.log"), "a", encoding="utf-8"); self.day = d
        return self.fh

    def write(self, s):
        if not s: return
        out = []
        for part in s.splitlines(True):
            if self.bol: out.append(datetime.now().strftime("[%H:%M:%S] "))
            out.append(part); self.bol = part.endswith("\n")
        txt = "".join(out)
        try: self.stream.write(txt); self.stream.flush()
        except Exception: pass
        try: f = self._file(); f.write(txt); f.flush()
        except Exception: pass

    def flush(self):
        try: self.stream.flush()
        except Exception: pass


def init():
    sys.stdout = _Tee(sys.__stdout__); sys.stderr = _Tee(sys.__stderr__)
    print(f"\n===== Session started {datetime.now():%Y-%m-%d %H:%M:%S} =====")
