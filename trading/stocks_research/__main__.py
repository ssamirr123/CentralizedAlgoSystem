"""
Run a scan from the command line, without the API or database -- handy for
a quick check on a machine that can reach Yahoo/NSE:

    python -m trading.stocks_research --market US --tickers AAPL,MSFT,JPM
    python -m trading.stocks_research --market NSE --min-score 6.5 --top 20
"""
from __future__ import annotations

import argparse

from trading.stocks_research.engine import ScanParams, run_scan
from trading.stocks_research.fetchers import YFinanceFetcher


def main() -> None:
    p = argparse.ArgumentParser(description="Stocks Research Engine scan")
    p.add_argument("--market", choices=["NSE", "US"], default="NSE")
    p.add_argument("--tickers", default="", help="US tickers, comma separated")
    p.add_argument("--min-score", type=float, default=6.5)
    p.add_argument("--volume-multiple", type=float, default=2.0)
    p.add_argument("--rsi-min", type=float, default=50.0)
    p.add_argument("--top", type=int, default=50)
    a = p.parse_args()
    tickers = tuple(t.strip().upper() for t in a.tickers.split(",") if t.strip())
    params = ScanParams(market=a.market, tickers=tickers, min_score=a.min_score,
                        volume_multiple=a.volume_multiple, rsi_min=a.rsi_min, top_n=a.top)

    def progress(stage: str, done: int, total: int) -> None:
        print(f"\r{stage:<13} {done}/{total}", end="", flush=True)

    out = run_scan(params, YFinanceFetcher(), progress=progress)
    print("\n", {k: v for k, v in out.funnel.items() if k != "missing_prices"})
    print(f"{'#':>3} {'Ticker':<12} {'Price':>10} {'P/E':>7} {'Score':>6} {'VolX':>6} {'RSI':>6}  Name")
    for r in out.results:
        pe = "—" if r["pe"] is None else f"{r['pe']:.1f}"
        print(f"{r['rank']:>3} {r['ticker']:<12} {r['price']:>10.2f} {pe:>7} {r['score']:>6.1f} "
              f"{r['volume_ratio']:>6.2f} {r['rsi']:>6.1f}  {r['name'] or ''}")
    print("Research screen only -- not investment advice.")


if __name__ == "__main__":
    main()
