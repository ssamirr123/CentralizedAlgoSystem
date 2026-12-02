"""
Network I/O for the Stocks Research Engine: the Nifty 500 constituent list
(NSE) and prices / fundamentals (yfinance). yfinance and requests are
imported lazily so the package and its tests never need them or the
network -- tests inject a fake object with the same three methods.
"""
from __future__ import annotations

import csv
import io
import logging
import time
from pathlib import Path
from typing import Protocol

import pandas as pd

from trading.core.config import load_settings

logger = logging.getLogger("trading.stocks_research.fetchers")

NIFTY500_URLS = (
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
    "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv",
)
_HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*"}


class Fetcher(Protocol):
    def universe_nse(self) -> list[dict]: ...
    def prices(self, yahoo_symbols: list[str]) -> dict[str, pd.DataFrame]: ...
    def fundamentals(self, yahoo_symbol: str) -> dict | None: ...
    def search(self, query: str, market: str, limit: int = 10) -> list[dict]: ...


def yahoo_symbol(market: str, symbol: str) -> str:
    s = symbol.strip().upper()
    if market == "NSE" and not s.endswith(".NS"):
        return f"{s}.NS"
    return s


US_EXCHANGES = {"NYQ", "NMS", "NGM", "NCM", "ASE", "PCX", "BTS", "NYS", "NAS"}
NSE_EXCHANGES = {"NSI"}


def filter_search_quotes(quotes: list[dict], market: str, limit: int = 10) -> list[dict]:
    """Keep equities/ETFs listed on the chosen market and shape them for the UI."""
    allowed = NSE_EXCHANGES if market == "NSE" else US_EXCHANGES
    out: list[dict] = []
    for q in quotes or []:
        sym = str(q.get("symbol") or "").upper()
        if not sym or q.get("exchange") not in allowed or q.get("quoteType") not in ("EQUITY", "ETF"):
            continue
        ticker = sym.removesuffix(".NS") if market == "NSE" else sym
        if any(o["ticker"] == ticker for o in out):
            continue
        out.append({"ticker": ticker, "yahoo_symbol": sym,
                    "name": q.get("longname") or q.get("shortname") or ticker,
                    "exchange": q.get("exchDisp") or q.get("exchange"), "type": q.get("quoteType")})
        if len(out) >= limit:
            break
    return out


def match_universe(rows: list[dict], query: str, limit: int = 10) -> list[dict]:
    """Offline fallback for NSE: match a query against the Nifty 500 list."""
    q = query.strip().upper()
    if not q:
        return []
    scored = []
    for r in rows:
        sym, name = r["symbol"].upper(), (r.get("name") or "").upper()
        if sym == q:
            rank = 0
        elif sym.startswith(q):
            rank = 1
        elif name.startswith(q):
            rank = 2
        elif q in name or q in sym:
            rank = 3
        else:
            continue
        scored.append((rank, sym, r))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [{"ticker": s, "yahoo_symbol": f"{s}.NS", "name": r.get("name") or s, "exchange": "NSE", "type": "EQUITY"}
            for _, s, r in scored[:limit]]


def parse_nifty500_csv(text: str) -> list[dict]:
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        sym = (r.get("Symbol") or "").strip().upper()
        if not sym or (r.get("Series") or "EQ").strip().upper() != "EQ":
            continue
        rows.append({"symbol": sym, "name": (r.get("Company Name") or "").strip(),
                     "industry": (r.get("Industry") or "").strip()})
    return rows


# --- statement row helpers -------------------------------------------------
def _row(df: pd.DataFrame | None, names: tuple[str, ...], cols: list) -> list[float | None]:
    if df is None or df.empty:
        return [None] * len(cols)
    for n in names:
        if n in df.index:
            out = []
            for c in cols:
                v = df.at[n, c] if c in df.columns else None
                out.append(None if v is None or pd.isna(v) else float(v))
            return out
    return [None] * len(cols)


INCOME_ROWS = {
    "revenue": ("Total Revenue", "Operating Revenue"),
    "operating_income": ("Operating Income", "Total Operating Income As Reported"),
    "ebit": ("EBIT",),
    "net_income": ("Net Income", "Net Income Common Stockholders", "Net Income From Continuing Operation Net Minority Interest"),
    "interest_expense": ("Interest Expense", "Interest Expense Non Operating"),
}
BALANCE_ROWS = {
    "total_debt": ("Total Debt",),
    "equity": ("Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"),
    "total_assets": ("Total Assets",),
    "current_assets": ("Current Assets",),
    "current_liabilities": ("Current Liabilities",),
}


def statements_to_raw(info: dict, income: pd.DataFrame | None, balance: pd.DataFrame | None,
                      quarterly_income: pd.DataFrame | None) -> dict:
    """Shape yfinance frames into the dict scoring.derive_metrics expects.
    Annual lists run oldest -> newest over the income statement's years."""
    cols = sorted(list(income.columns), key=pd.Timestamp)[-5:] if income is not None and not income.empty else []
    annual = {k: _row(income, names, cols) for k, names in INCOME_ROWS.items()}
    bcols = cols
    if balance is not None and not balance.empty and cols:
        # align balance-sheet columns to the income years (same fiscal year ends)
        bmap = {pd.Timestamp(c).year: c for c in balance.columns}
        bcols = [bmap.get(pd.Timestamp(c).year) for c in cols]
    for k, names in BALANCE_ROWS.items():
        vals = _row(balance, names, [c for c in bcols if c is not None]) if balance is not None else []
        it = iter(vals)
        annual[k] = [next(it, None) if c is not None else None for c in bcols] if bcols else []
    # EBIT fallback: operating income
    annual["ebit"] = [e if e is not None else o for e, o in zip(annual["ebit"], annual["operating_income"])]

    ttm: dict = {}
    if quarterly_income is not None and not quarterly_income.empty and quarterly_income.shape[1] >= 8:
        q = sorted(list(quarterly_income.columns), key=pd.Timestamp)[-8:]
        for key, names in (("revenue", INCOME_ROWS["revenue"]), ("net_income", INCOME_ROWS["net_income"])):
            vals = _row(quarterly_income, names, q)
            if all(v is not None for v in vals):
                ttm[f"{key}_prev"], ttm[key] = sum(vals[:4]), sum(vals[4:])

    pe = info.get("trailingPE")
    try:
        pe = float(pe) if pe is not None else None
    except (TypeError, ValueError):
        pe = None
    return {
        "name": info.get("longName") or info.get("shortName"),
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "currency": info.get("currency"),
        "pe": pe,
        "years": [pd.Timestamp(c).strftime("%Y-%m") for c in cols],
        "annual": annual,
        "ttm": ttm,
    }


class YFinanceFetcher:
    """Real implementation. Polite by default: batched price downloads and a
    short pause between per-ticker fundamentals calls."""

    def __init__(self, pause_s: float = 0.4, batch: int = 100) -> None:
        self.pause_s = pause_s
        self.batch = batch

    def universe_nse(self) -> list[dict]:
        path = load_settings().stocks_research_nifty500_csv
        if path and Path(path).is_file():
            return parse_nifty500_csv(Path(path).read_text(encoding="utf-8-sig"))
        import requests

        last_err: Exception | None = None
        for url in NIFTY500_URLS:
            try:
                r = requests.get(url, headers=_HEADERS, timeout=30)
                r.raise_for_status()
                rows = parse_nifty500_csv(r.content.decode("utf-8-sig"))
                if len(rows) >= 400:
                    return rows
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("nifty500 list fetch failed from %s: %s", url, exc)
        raise RuntimeError(
            "Could not download the Nifty 500 list from NSE. Set STOCKS_RESEARCH_NIFTY500_CSV to a "
            f"local copy of ind_nifty500list.csv. Last error: {last_err}"
        )

    def prices(self, yahoo_symbols: list[str]) -> dict[str, pd.DataFrame]:
        import yfinance as yf

        out: dict[str, pd.DataFrame] = {}
        for i in range(0, len(yahoo_symbols), self.batch):
            chunk = yahoo_symbols[i:i + self.batch]
            try:
                df = yf.download(chunk, period="4mo", interval="1d", auto_adjust=True,
                                 group_by="ticker", progress=False, threads=True)
            except Exception as exc:  # noqa: BLE001
                logger.warning("price download failed for batch %d: %s", i // self.batch, exc)
                continue
            if df is None or df.empty:
                continue
            for sym in chunk:
                try:
                    sub = df[sym] if isinstance(df.columns, pd.MultiIndex) else df
                except KeyError:
                    continue
                sub = sub.dropna(how="all")
                if not sub.empty:
                    idx = pd.to_datetime(sub.index)
                    sub.index = idx.tz_localize(None) if idx.tz is not None else idx
                    out[sym] = sub
        return out

    def fundamentals(self, yahoo_symbol: str) -> dict | None:
        import yfinance as yf

        try:
            t = yf.Ticker(yahoo_symbol)
            info = t.info or {}
            raw = statements_to_raw(info, t.income_stmt, t.balance_sheet, t.quarterly_income_stmt)
        except Exception as exc:  # noqa: BLE001
            logger.warning("fundamentals fetch failed for %s: %s", yahoo_symbol, exc)
            return None
        finally:
            time.sleep(self.pause_s)
        if not raw["years"] and raw["pe"] is None:
            return None
        return raw

    def search(self, query: str, market: str, limit: int = 10) -> list[dict]:
        import yfinance as yf

        q = query.strip()
        if len(q) < 2:
            return []
        try:
            quotes = yf.Search(q, max_results=25, news_count=0, lists_count=0).quotes
        except Exception as exc:  # noqa: BLE001
            logger.warning("symbol search failed for %r: %s", q, exc)
            quotes = []
        out = filter_search_quotes(quotes, market, limit)
        if not out and market == "NSE":
            try:
                out = match_universe(self.universe_nse(), q, limit)
            except Exception:  # noqa: BLE001
                out = []
        return out
