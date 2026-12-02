"""
Scan orchestration. Order matters for speed: price/volume/RSI for the whole
universe come from a few batched downloads (~1 min for 500 names), and the
expensive per-ticker fundamentals are fetched only for stocks that already
pass the volume and RSI rules (usually a handful), using a cache.

``run_scan`` is synchronous and takes its I/O through injected callables,
so tests drive it with fakes and no database.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from trading.stocks_research import scoring, technicals
from trading.stocks_research.fetchers import Fetcher, yahoo_symbol

MARKETS = ("NSE", "US")
MAX_US_TICKERS = 100


@dataclass(frozen=True)
class ScanParams:
    market: str
    tickers: tuple[str, ...] = ()
    min_score: float = 6.5
    volume_multiple: float = 2.0
    rsi_min: float = 50.0
    top_n: int = 50

    def to_dict(self) -> dict:
        return {"market": self.market, "tickers": list(self.tickers), "min_score": self.min_score,
                "volume_multiple": self.volume_multiple, "rsi_min": self.rsi_min, "top_n": self.top_n}


@dataclass
class ScanOutcome:
    results: list[dict]
    funnel: dict
    errors: list[str] = field(default_factory=list)


Progress = Callable[[str, int, int], None]
# (yahoo_symbol) -> cached {"raw":..., "fetched_at":...} or None
CacheGet = Callable[[str], dict | None]
CachePut = Callable[[str, str, dict], None]


def _noop(*_a, **_k) -> None:
    return None


def run_scan(params: ScanParams, fetcher: Fetcher, *, cache_get: CacheGet = lambda _s: None,
             cache_put: CachePut = _noop, progress: Progress = _noop) -> ScanOutcome:
    if params.market not in MARKETS:
        raise ValueError(f"unknown market {params.market}")

    # 1. universe
    progress("UNIVERSE", 0, 1)
    meta: dict[str, dict] = {}
    if params.market == "NSE":
        for row in fetcher.universe_nse():
            meta[yahoo_symbol("NSE", row["symbol"])] = {"ticker": row["symbol"], "name": row.get("name"),
                                                       "industry": row.get("industry")}
    else:
        for t in params.tickers[:MAX_US_TICKERS]:
            meta[yahoo_symbol("US", t)] = {"ticker": t.upper(), "name": None, "industry": None}
    symbols = list(meta)
    funnel = {"universe": len(symbols)}
    if not symbols:
        return ScanOutcome([], funnel | {"with_prices": 0, "volume_pass": 0, "rsi_pass": 0,
                                        "technical_pass": 0, "scored": 0, "score_pass": 0})

    # 2. prices -> technicals for everyone
    progress("PRICES", 0, len(symbols))
    bars = fetcher.prices(symbols)
    tech: dict[str, technicals.Technicals] = {}
    for sym, df in bars.items():
        t = technicals.compute(df)
        if t is not None:
            tech[sym] = t
    progress("PRICES", len(symbols), len(symbols))
    vol_ok = {s for s, t in tech.items() if t.volume_ratio > params.volume_multiple}
    rsi_ok = {s for s, t in tech.items() if t.rsi > params.rsi_min}
    candidates = sorted(vol_ok & rsi_ok)
    missing = [meta[s]["ticker"] for s in symbols if s not in tech]

    # 3. fundamentals only for the technical passers
    results: list[dict] = []
    scored = 0
    for i, sym in enumerate(candidates):
        progress("FUNDAMENTALS", i, len(candidates))
        cached = cache_get(sym)
        raw = cached["raw"] if cached else None
        if raw is None:
            raw = fetcher.fundamentals(sym)
            if raw is not None:
                cache_put(sym, params.market, raw)
        if raw is None:
            continue
        scored += 1
        sr = scoring.score_raw(raw)
        if sr.score < params.min_score:
            continue
        t = tech[sym]
        results.append({
            "ticker": meta[sym]["ticker"],
            "yahoo_symbol": sym,
            "name": raw.get("name") or meta[sym]["name"],
            "sector": raw.get("sector") or meta[sym]["industry"],
            "industry": raw.get("industry"),
            "currency": raw.get("currency") or ("INR" if params.market == "NSE" else "USD"),
            "price": round(t.price, 2),
            "change_pct": None if t.change_pct is None else round(t.change_pct, 2),
            "pe": None if raw.get("pe") is None else round(raw["pe"], 2),
            "score": sr.score,
            "band": sr.band,
            "kind": sr.kind,
            "coverage": sr.coverage,
            "metrics_of": sr.of,
            "points": sr.points,
            "values": sr.values,
            "notes": sr.notes,
            "volume": int(t.volume),
            "avg_volume_20": int(t.avg_volume_20),
            "volume_ratio": round(t.volume_ratio, 2),
            "rsi": round(t.rsi, 1),
            "bar_date": t.last_date,
        })
    progress("FUNDAMENTALS", len(candidates), len(candidates))

    results.sort(key=lambda r: (-r["score"], -r["volume_ratio"], -r["rsi"]))
    n_pass = len(results)
    results = results[: params.top_n]
    for rank, r in enumerate(results, 1):
        r["rank"] = rank
    last_dates = sorted({t.last_date for t in tech.values()})
    funnel |= {
        "with_prices": len(tech),
        "volume_pass": len(vol_ok),
        "rsi_pass": len(rsi_ok),
        "technical_pass": len(candidates),
        "scored": scored,
        "score_pass": n_pass,
        "bar_date": last_dates[-1] if last_dates else None,
        "missing_prices": missing[:50],
        "computed_at": datetime.now(timezone.utc).isoformat(),
    }
    return ScanOutcome(results, funnel)
