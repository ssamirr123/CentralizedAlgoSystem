"""
Market-data CSVs -> Parquet data lake (+ optional sync to S3).

Run on the machine that holds the CSV folders (Samir's Mac):

    python -m trading.data_lake.convert                       # convert everything that changed
    python -m trading.data_lake.convert --only NIFTY SENSEX   # some instruments
    python -m trading.data_lake.convert --sync s3://my-bucket/data_lake   # convert, then `aws s3 sync`
    python -m trading.data_lake.convert --check               # report what would change, write nothing

Source layout (one folder per instrument, e.g. NIFTY_Option_&_Spot_Data, CRUDEOIL_Options_&_Futures_Data):
    <src>/<INSTR>_.../<YYYY>/<YYYY-MM-DD expiry>/<expiry>_<strike><CE|PE>.csv   (Date dd/mm/yyyy, Time, OHLC, Volume, Open Interest)
    <src>/<INSTR>_.../*.csv, FUT/*.csv, NIFTY_FUT_1min/*.csv                    (spot, futures, expiry lists)

Lake layout (instrument = folder name up to the first "_"):
    <out>/<INSTR>/options/<YYYY>/<expiry>.parquet   one file per expiry: ts, strike, opt, open, high, low, close, volume, oi
    <out>/<INSTR>/files/<same relative path>.parquet  every other CSV, columns as in the CSV plus ts when Date/Time exist
    <out>/<INSTR>/_manifest.json                    rows and source-file counts per output file

Incremental: an output is rebuilt only when a source CSV is newer than it (new days, new strikes, a re-download), so a
daily run after the data fetchers touches only the current expiries. Row counts are checked against the CSVs on every
write. Non-CSV files (.exe, .json state, .DS_Store) and "Claude outputs" are ignored. Prices are kept as float64 (exact).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DEFAULT_SRC = Path.home() / "Trading Strategy" / "Obsidian" / "data"
DEFAULT_OUT = Path.home() / "Trading Strategy" / "data_lake"
EXPIRY_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")
YEAR_DIR = re.compile(r"^\d{4}$")
OPT_FILE = re.compile(r"^(?P<exp>\d{4}-\d{2}-\d{2})_(?P<strike>\d+(?:\.\d+)?)(?P<opt>CE|PE)\.csv$")
SKIP_DIRS = {"Claude outputs"}
OPT_COLS = ["ts", "strike", "opt", "open", "high", "low", "close", "volume", "oi"]


def instrument_of(folder: str) -> str:
    return folder.split("_")[0].upper()


def _newest_mtime(paths) -> float:
    return max((p.stat().st_mtime for p in paths), default=0.0)


def _needs_build(target: Path, sources) -> bool:
    return not target.exists() or target.stat().st_mtime < _newest_mtime(sources)


def _parse_ts(date, time_):
    """Date dd/mm/yyyy or yyyy-mm-dd plus HH:MM[:SS] -> naive IST datetime64."""
    import pandas as pd
    s = date.astype(str).str.strip() + " " + time_.astype(str).str.strip()
    first = str(date.iloc[0]) if len(date) else ""
    fmt = "%d/%m/%Y %H:%M:%S" if "/" in first else "%Y-%m-%d %H:%M:%S"
    ts = pd.to_datetime(s, format=fmt, errors="coerce")
    if ts.isna().any():  # times without seconds, mixed formats
        ts = ts.fillna(pd.to_datetime(s, errors="coerce", dayfirst="/" in first))
    return ts


def _write(df, target: Path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".parquet.tmp")
    pq.write_table(pa.Table.from_pandas(df, preserve_index=False), tmp, compression="zstd", compression_level=6)
    os.replace(tmp, target)


def build_expiry(folder: str, target: str) -> dict:
    """All option CSVs of one expiry folder -> one Parquet file. Returns rows / files read and written."""
    import pandas as pd
    parts, rows_in, files = [], 0, 0
    for f in sorted(Path(folder).glob("*.csv")):
        m = OPT_FILE.match(f.name)
        if not m:
            continue
        try:
            x = pd.read_csv(f)
        except Exception:
            continue
        files += 1
        if x.empty:
            continue
        rows_in += len(x)
        cols = {c.lower().replace(" ", ""): c for c in x.columns}
        out = pd.DataFrame({
            "ts": _parse_ts(x[cols["date"]], x[cols["time"]]),
            "strike": float(m["strike"]),
            "opt": m["opt"],
            "open": pd.to_numeric(x[cols["open"]], errors="coerce"),
            "high": pd.to_numeric(x[cols["high"]], errors="coerce"),
            "low": pd.to_numeric(x[cols["low"]], errors="coerce"),
            "close": pd.to_numeric(x[cols["close"]], errors="coerce"),
            "volume": pd.to_numeric(x[cols["volume"]], errors="coerce") if "volume" in cols else float("nan"),
            "oi": pd.to_numeric(x[cols["openinterest"]], errors="coerce") if "openinterest" in cols else float("nan"),
        })
        parts.append(out)
    if not parts:
        return dict(target=target, rows=0, files=files, skipped="no option rows")
    df = pd.concat(parts, ignore_index=True).sort_values(["opt", "strike", "ts"], kind="stable")
    df["opt"] = df["opt"].astype("category")
    if len(df) != rows_in:
        raise RuntimeError(f"{folder}: row count changed {rows_in} -> {len(df)}")
    _write(df, Path(target))
    return dict(target=target, rows=len(df), files=files)


def build_file(src: str, target: str) -> dict:
    """Any other CSV (spot, futures, expiry list) -> Parquet with the same columns, plus ts when Date/Time exist."""
    import pandas as pd
    x = pd.read_csv(src)
    cols = {c.lower(): c for c in x.columns}
    if "date" in cols and "time" in cols and len(x):
        x.insert(0, "ts", _parse_ts(x[cols["date"]], x[cols["time"]]))
    _write(x, Path(target))
    return dict(target=target, rows=len(x), files=1)


def plan(src: Path, out: Path, only=None):
    """(kind, source(s), target) for every output that is missing or older than its sources."""
    jobs, total = [], 0
    for inst_dir in sorted(p for p in src.iterdir() if p.is_dir()):
        inst = instrument_of(inst_dir.name)
        if only and inst not in only:
            continue
        for year in sorted(p for p in inst_dir.iterdir() if p.is_dir() and YEAR_DIR.match(p.name)):
            for exp in sorted(p for p in year.iterdir() if p.is_dir() and EXPIRY_DIR.match(p.name)):
                total += 1
                target = out / inst / "options" / year.name / f"{exp.name}.parquet"
                srcs = list(exp.glob("*.csv"))
                if srcs and _needs_build(target, srcs + [exp]):
                    jobs.append(("expiry", str(exp), str(target)))
        for f in sorted(inst_dir.rglob("*.csv")):
            rel = f.relative_to(inst_dir)
            if any(part in SKIP_DIRS for part in rel.parts) or (rel.parts and YEAR_DIR.match(rel.parts[0])):
                continue
            total += 1
            target = out / inst / "files" / rel.with_suffix(".parquet")
            if _needs_build(target, [f]):
                jobs.append(("file", str(f), str(target)))
    return jobs, total


def _run(job):
    kind, s, t = job
    try:
        return build_expiry(s, t) if kind == "expiry" else build_file(s, t)
    except Exception as e:  # keep going; report at the end
        return dict(target=t, error=f"{type(e).__name__}: {e}")


def _update_manifest(out: Path, results):
    by_inst = {}
    for r in results:
        if "error" in r:
            continue
        rel = Path(r["target"]).relative_to(out)
        by_inst.setdefault(rel.parts[0], {})[str(Path(*rel.parts[1:]))] = {k: r[k] for k in ("rows", "files") if k in r}
    for inst, entries in by_inst.items():
        mf = out / inst / "_manifest.json"
        cur = json.loads(mf.read_text()) if mf.exists() else {}
        cur.update(entries)
        mf.write_text(json.dumps(dict(sorted(cur.items())), indent=1))


def sync(out: Path, dest: str, dry_run: bool = False) -> int:
    """`aws s3 sync` the lake to dest (s3://bucket/prefix): uploads only new or changed files. Needs the AWS CLI."""
    if not shutil.which("aws"):
        print("[SYNC] AWS CLI not found - install it (brew install awscli) and run `aws configure`.")
        return 1
    cmd = ["aws", "s3", "sync", str(out), dest, "--exclude", "*.tmp", "--exclude", ".DS_Store", "--only-show-errors"]
    if dry_run:
        cmd.append("--dryrun")
    print("[SYNC]", " ".join(cmd))
    return subprocess.call(cmd)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC, help=f"folder with the instrument folders (default {DEFAULT_SRC})")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"lake folder (default {DEFAULT_OUT})")
    ap.add_argument("--only", nargs="*", help="instruments, e.g. NIFTY SENSEX CRUDEOIL")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--check", action="store_true", help="only report what would be built")
    ap.add_argument("--sync", metavar="S3_URI", help="after converting, aws s3 sync the lake to this s3://bucket/prefix")
    ap.add_argument("--sync-dry-run", action="store_true")
    a = ap.parse_args(argv)
    only = {s.upper() for s in a.only} if a.only else None
    if not a.src.is_dir():
        print(f"[ERROR] source folder not found: {a.src}"); return 2
    jobs, total = plan(a.src, a.out, only)
    print(f"[PLAN] {len(jobs)} of {total} outputs to build ({sum(j[0] == 'expiry' for j in jobs)} expiries, {sum(j[0] == 'file' for j in jobs)} other files) -> {a.out}")
    if a.check:
        for j in jobs[:20]:
            print("   ", j[0], j[2])
        return 0
    t0, results = time.time(), []
    if jobs:
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            for i, r in enumerate(ex.map(_run, jobs, chunksize=4), 1):
                results.append(r)
                if "error" in r:
                    print("[ERROR]", r["target"], r["error"])
                if i % 200 == 0 or i == len(jobs):
                    print(f"[BUILD] {i}/{len(jobs)} ({time.time() - t0:.0f}s)")
        _update_manifest(a.out, results)
    errors = [r for r in results if "error" in r]
    rows = sum(r.get("rows", 0) for r in results)
    print(f"[DONE] {len(results) - len(errors)} written, {len(errors)} errors, {rows:,} rows, {time.time() - t0:.0f}s")
    if a.sync:
        rc = sync(a.out, a.sync, a.sync_dry_run)
        if rc:
            return rc
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
