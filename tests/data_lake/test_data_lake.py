"""trading.data_lake: CSV folders -> Parquet lake, incremental rebuilds, reader helpers (no network)."""
import os
import time

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("pyarrow")

from trading.data_lake import convert, reader  # noqa: E402

HDR = "Date,Time,Open,High,Low,Close,Volume,Open Interest\n"


def _src(tmp_path):
    src = tmp_path / "data"
    exp = src / "NIFTY_Option_&_Spot_Data" / "2026" / "2026-12-15"; exp.mkdir(parents=True)
    (exp / "2026-12-15_24000CE.csv").write_text(HDR + "15/12/2026,09:15:00,100,101,99,100.5,650,0\n15/12/2026,09:20:00,98,99,97,98.25,1300,650\n")
    (exp / "2026-12-15_24000PE.csv").write_text(HDR + "15/12/2026,09:19:00,80,81,79,80.05,65,0\n")
    (exp / "notes.txt").write_text("ignore me")
    inst = src / "NIFTY_Option_&_Spot_Data"
    (inst / "2018to2026_Nifty_Spot_ICICI.csv").write_text("Date,Time,Open,High,Low,Close\n2026-12-15,09:15:00,24010.5,24020,24000,24015.25\n")
    (inst / "Claude outputs").mkdir(); (inst / "Claude outputs" / "x.csv").write_text("a,b\n1,2\n")
    (inst / "AmiBroker.exe").write_bytes(b"MZ")
    fut = src / "CRUDEOIL_Options_&_Futures_Data" / "FUT"; fut.mkdir(parents=True)
    (fut / "CRUDEOIL19JAN27_FUT.csv").write_text(HDR.strip() + ",Expiry\n01/01/2021,09:03:00,3533,3533,3533,3533,3,1120,2021-01-20\n")
    return src


def test_convert_layout_rows_and_exact_prices(tmp_path):
    src, out = _src(tmp_path), tmp_path / "lake"
    assert convert.main(["--src", str(src), "--out", str(out), "--workers", "1"]) == 0
    df = pd.read_parquet(out / "NIFTY" / "options" / "2026" / "2026-12-15.parquet")
    assert list(df.columns) == convert.OPT_COLS and len(df) == 3
    ce = df[df.opt == "CE"].sort_values("ts")
    assert ce.close.tolist() == [100.5, 98.25] and ce.strike.iloc[0] == 24000.0
    assert str(ce.ts.iloc[1]) == "2026-12-15 09:20:00" and ce.oi.iloc[1] == 650
    spot = pd.read_parquet(out / "NIFTY" / "files" / "2018to2026_Nifty_Spot_ICICI.parquet")
    assert spot.Close.iloc[0] == 24015.25 and str(spot.ts.iloc[0]) == "2026-12-15 09:15:00"
    assert (out / "CRUDEOIL" / "files" / "FUT" / "CRUDEOIL19JAN27_FUT.parquet").exists()
    assert not list(out.rglob("x.parquet"))                     # "Claude outputs" skipped
    mf = (out / "NIFTY" / "_manifest.json").read_text()
    assert '"options/2026/2026-12-15.parquet"' in mf and '"rows": 3' in mf


def test_incremental_rebuilds_only_changed_expiry(tmp_path):
    src, out = _src(tmp_path), tmp_path / "lake"
    convert.main(["--src", str(src), "--out", str(out), "--workers", "1"])
    jobs, total = convert.plan(src, out)
    assert jobs == [] and total == 3
    time.sleep(0.05)
    f = src / "NIFTY_Option_&_Spot_Data" / "2026" / "2026-12-15" / "2026-12-15_24000PE.csv"
    f.write_text(f.read_text() + "15/12/2026,09:21:00,82,83,81,82.0,65,65\n")
    later = time.time() + 5; os.utime(f, (later, later))
    jobs, _ = convert.plan(src, out)
    assert [j[0] for j in jobs] == ["expiry"]
    convert.main(["--src", str(src), "--out", str(out), "--workers", "1"])
    assert len(pd.read_parquet(out / "NIFTY" / "options" / "2026" / "2026-12-15.parquet")) == 4


def test_check_writes_nothing_and_only_filters(tmp_path):
    src, out = _src(tmp_path), tmp_path / "lake"
    assert convert.main(["--src", str(src), "--out", str(out), "--check"]) == 0 and not out.exists()
    convert.main(["--src", str(src), "--out", str(out), "--workers", "1", "--only", "crudeoil"])
    assert (out / "CRUDEOIL").exists() and not (out / "NIFTY").exists()


def test_reader_expiries_chain_and_file(tmp_path):
    src, out = _src(tmp_path), tmp_path / "lake"
    convert.main(["--src", str(src), "--out", str(out), "--workers", "1"])
    reader._options.cache_clear()
    assert reader.expiries("NIFTY", base=str(out)) == ["2026-12-15"]
    ch = reader.chain("NIFTY", "2026-12-15", "2026-12-15", at="09:19", base=str(out))
    got = {(r.opt, r.strike): r.close for r in ch.itertuples()}
    assert got == {("CE", 24000.0): 100.5, ("PE", 24000.0): 80.05}
    assert reader.file("NIFTY", "2018to2026_Nifty_Spot_ICICI", base=str(out)).Close.iloc[0] == 24015.25


def test_sync_without_aws_cli_fails_cleanly(tmp_path, monkeypatch):
    monkeypatch.setattr(convert.shutil, "which", lambda _: None)
    assert convert.sync(tmp_path, "s3://bucket/lake") == 1
