# Data lake: CSV folders → Parquet (+ S3)

Converts the market-data folders in `~/Trading Strategy/Obsidian/data` (NIFTY, SENSEX, CRUDEOIL, GOLDM, NATURALGAS,
SILVERM) into a Parquet lake that research and backtests read about 10× faster, at about 15% of the size.

Measured on NIFTY 2025 options (53 expiries): 2.5 GB CSV → 376 MB Parquet, 50.2M rows, 30 s on 4 cores; one expiry
reads in 0.04 s instead of 0.40 s for its 217 CSVs; prices and OI identical to the CSVs.

## Layout

```
~/Trading Strategy/data_lake/
  NIFTY/options/2025/2025-12-30.parquet     one file per expiry: ts, strike, opt, open, high, low, close, volume, oi
  NIFTY/files/2018to2026_Nifty_Spot_ICICI.parquet   spot, futures, expiry lists: same columns as the CSV + ts
  CRUDEOIL/files/FUT/CRUDEOIL19JAN27_FUT.parquet
  NIFTY/_manifest.json                      rows and source-file counts per output
```

The lake lives outside the Obsidian vault so the vault doesn't sync another 5 GB. Runs are incremental: only expiries
or files whose CSVs changed since the last run are rebuilt, so a daily run after the fetchers takes seconds.

## Use

```
pip install pyarrow pandas
python -m trading.data_lake.convert --check
python -m trading.data_lake.convert
python -m trading.data_lake.convert --only NIFTY SENSEX
python -m trading.data_lake.convert --sync s3://samir-market-data/lake
```

`--src` / `--out` change the folders, `--workers` sets the number of processes.

In research code:

```python
from trading.data_lake import reader as R
R.expiries("NIFTY")[-3:]
df = R.options("NIFTY", "2025-12-30")
ch = R.chain("NIFTY", "2025-12-30", "2025-12-30", at="09:20")
spot = R.file("NIFTY", "2018to2026_Nifty_Spot_ICICI")
```

Set `DATA_LAKE_ROOT` to point the reader somewhere else (for example a synced copy on EC2).

## S3 (one-time setup, Mumbai region)

```
brew install awscli
aws configure
aws s3api create-bucket --bucket samir-market-data --region ap-south-1 --create-bucket-configuration LocationConstraint=ap-south-1
aws s3api put-public-access-block --bucket samir-market-data --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
python -m trading.data_lake.convert --sync s3://samir-market-data/lake
```

Bucket names are global: pick your own if that one is taken. `aws configure` keys stay in `~/.aws/` on the Mac, never
in this repo. On EC2 use an IAM role with read access to the bucket instead of keys, then
`aws s3 sync s3://samir-market-data/lake /data/lake` and `DATA_LAKE_ROOT=/data/lake`.

Cost: the whole lake should be about 4–5 GB; S3 Standard in ap-south-1 is about $0.025/GB-month, so roughly $0.12/month
(about ₹10) plus small request charges. Uploads are free; downloads to EC2 in the same region are free.
