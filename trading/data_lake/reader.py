"""
Read the Parquet data lake (built by trading.data_lake.convert) in research and backtests.

    from trading.data_lake import reader as R
    R.expiries("NIFTY")[-3:]                      # ['2026-12-01', '2026-12-08', '2026-12-15']
    df = R.options("NIFTY", "2026-12-15")         # whole expiry: ts, strike, opt, open, high, low, close, volume, oi
    ch = R.chain("NIFTY", "2026-12-15", "2026-12-15", at="09:20")   # last close per strike/opt at or before 09:20
    sp = R.file("NIFTY", "2018to2026_Nifty_Spot_ICICI")            # any other converted CSV, by name

Root: DATA_LAKE_ROOT env var, else ~/Trading Strategy/data_lake. Works the same on a local folder or an S3 copy
mounted/synced to disk; for direct S3 reads pass root="s3://bucket/prefix" (needs s3fs).
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path


def root() -> str:
    return os.environ.get("DATA_LAKE_ROOT", str(Path.home() / "Trading Strategy" / "data_lake"))


def expiries(inst: str, base: str | None = None) -> list[str]:
    p = Path(base or root()) / inst.upper() / "options"
    return sorted(f.stem for f in p.glob("*/*.parquet"))


@lru_cache(maxsize=8)
def _options(inst: str, expiry: str, base: str):
    import pandas as pd
    path = f"{base.rstrip('/')}/{inst.upper()}/options/{expiry[:4]}/{expiry}.parquet"
    return pd.read_parquet(path)


def options(inst: str, expiry: str, day: str | None = None, base: str | None = None):
    """All 1-minute bars of one expiry (optionally one trading day)."""
    df = _options(inst, expiry, base or root())
    if day:
        df = df[df.ts.dt.strftime("%Y-%m-%d") == day]
    return df


def chain(inst: str, expiry: str, day: str, at: str = "09:20", base: str | None = None):
    """Last bar at or before `at` (HH:MM) for every strike and side on `day`: strike, opt, ts, close, volume, oi."""
    import pandas as pd
    d = options(inst, expiry, day, base)
    cut = pd.Timestamp(f"{day} {at}:59")
    d = d[d.ts <= cut]
    return d.sort_values("ts").groupby(["opt", "strike"], observed=True).tail(1).reset_index(drop=True)


def file(inst: str, name: str, base: str | None = None):
    """A converted non-option CSV by its file name (without .csv), searched under <inst>/files/."""
    import pandas as pd
    b = Path(base or root()) / inst.upper() / "files"
    hits = sorted(b.rglob(f"{name}.parquet"))
    if not hits:
        raise FileNotFoundError(f"{name}.parquet not under {b}")
    return pd.read_parquet(hits[0])
