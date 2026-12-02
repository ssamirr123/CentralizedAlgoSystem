"""
Master Method stage-1 quality score, adapted to yfinance fundamentals.

Pure functions only -- no network, no yfinance import. ``derive_metrics``
turns the raw annual/TTM numbers a fetcher returns into (baseline, latest)
pairs; ``score_metrics`` applies the course's per-metric rule:

    0.5  if the baseline AND the latest value both meet the benchmark
  + 0.5  if the latest value also meets it and is at least as good as the
         baseline (lower-is-better metrics compare the other way)

Missing data scores 0 for that metric and is reported as ``None`` so the
UI can show coverage. Totals are scaled to /10.

Non-financials: 10 metrics. Financials (banks, insurers, NBFCs, capital
markets): 5 metrics -- leverage, margin, current-ratio and coverage ratios
are not meaningful for balance-sheet businesses.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import mean
from typing import Callable, Sequence

Number = float | int | None

# --- benchmarks (course stage 1, adapted) -------------------------------
SALES_GROWTH_MIN = 10.0
PROFIT_GROWTH_MIN = 10.0
OPM_MIN = 15.0
ROE_MIN = 15.0
ROCE_MIN = 15.0
DE_MAX = 1.0
CURRENT_RATIO_MIN = 1.5
INTEREST_COVER_MIN = 3.0
ROA_MIN = 8.0
ROA_MIN_BANK = 1.0
ROA_MIN_OTHER_FIN = 2.0
PEG_FULL = 1.0
PEG_HALF = 1.5

BANDS = ((8.5, "Exceptional"), (7.0, "Excellent"), (6.5, "Good"))

NON_FIN_METRICS = (
    "sales_growth", "profit_growth", "opm", "roe", "roce",
    "debt_equity", "current_ratio", "interest_cover", "valuation_peg", "roa",
)
FIN_METRICS = ("sales_growth", "profit_growth", "roe", "valuation_peg", "roa")

METRIC_LABELS = {
    "sales_growth": "Sales growth",
    "profit_growth": "Profit growth",
    "opm": "Operating margin",
    "roe": "ROE",
    "roce": "ROCE",
    "debt_equity": "Debt / equity",
    "current_ratio": "Current ratio",
    "interest_cover": "Interest cover",
    "valuation_peg": "Valuation (PEG)",
    "roa": "ROA",
}

_COVER_CAP = 99.0


@dataclass(frozen=True)
class MetricValue:
    baseline: float | None
    latest: float | None


@dataclass
class ScoreResult:
    score: float                      # 0..10, one decimal
    band: str
    kind: str                         # "non_financial" | "bank" | "financial"
    points: dict[str, float | None]   # metric -> 0 / 0.5 / 1, None = no data
    values: dict[str, dict]           # metric -> {"baseline":..,"latest":..}
    coverage: int                     # metrics with data
    of: int                           # metrics in this scheme
    notes: list[str] = field(default_factory=list)


# --- helpers ----------------------------------------------------------------
def _clean(xs: Sequence[Number]) -> list[float | None]:
    out: list[float | None] = []
    for x in xs or []:
        try:
            out.append(None if x is None else float(x))
        except (TypeError, ValueError):
            out.append(None)
    return [None if (v is not None and v != v) else v for v in out]  # NaN -> None


def _div(a: Number, b: Number, pct: bool = False) -> float | None:
    if a is None or b is None or b == 0:
        return None
    v = a / b
    return v * 100 if pct else v


def _series(num: Sequence[Number], den: Sequence[Number], pct: bool = False, positive_den: bool = False) -> list[float | None]:
    n, d = _clean(num), _clean(den)
    out = []
    for a, b in zip(n, d):
        if positive_den and (b is None or b <= 0):
            out.append(None)
        else:
            out.append(_div(a, b, pct))
    return out


def _split(series: list[float | None]) -> MetricValue:
    """latest = last non-null value; baseline = mean of the earlier non-null values."""
    idx = [i for i, v in enumerate(series) if v is not None]
    if not idx:
        return MetricValue(None, None)
    last = idx[-1]
    earlier = [series[i] for i in idx[:-1]]
    return MetricValue(mean(earlier) if earlier else None, series[last])


def cagr(first: Number, last: Number, years: int) -> float | None:
    if first is None or last is None or years <= 0 or first <= 0 or last <= 0:
        return None
    return ((last / first) ** (1 / years) - 1) * 100


def _growth(annual: Sequence[Number], ttm: Number, ttm_prev: Number) -> MetricValue:
    """baseline = CAGR across the annual years available; latest = TTM YoY if
    available, else the latest annual YoY."""
    a = _clean(annual)
    idx = [i for i, v in enumerate(a) if v is not None]
    base = None
    if len(idx) >= 2:
        base = cagr(a[idx[0]], a[idx[-1]], idx[-1] - idx[0])
    latest = None
    if ttm is not None and ttm_prev not in (None, 0) and ttm_prev > 0:
        latest = (ttm / ttm_prev - 1) * 100
    elif len(idx) >= 2 and a[idx[-2]] and a[idx[-2]] > 0:
        latest = (a[idx[-1]] / a[idx[-2]] - 1) * 100
    return MetricValue(base, latest)


def classify(sector: str | None, industry: str | None) -> str:
    s, i = (sector or "").lower(), (industry or "").lower()
    if "bank" in i:
        return "bank"
    if s in ("financial services", "financial") or any(
        k in i for k in ("insurance", "credit services", "capital markets", "asset management",
                         "financial data", "financial conglomerates", "mortgage", "exchange")
    ):
        return "financial"
    return "non_financial"


# --- derive ---------------------------------------------------------------
def derive_metrics(raw: dict) -> dict[str, MetricValue]:
    """raw = fetcher output: ``annual`` dict of oldest->newest lists, ``ttm``
    dict, and ``pe``. Every key is optional."""
    an = raw.get("annual") or {}
    ttm = raw.get("ttm") or {}
    rev, ni = an.get("revenue") or [], an.get("net_income") or []

    m: dict[str, MetricValue] = {}
    m["sales_growth"] = _growth(rev, ttm.get("revenue"), ttm.get("revenue_prev"))
    m["profit_growth"] = _growth(ni, ttm.get("net_income"), ttm.get("net_income_prev"))
    m["opm"] = _split(_series(an.get("operating_income") or [], rev, pct=True, positive_den=True))
    m["roe"] = _split(_series(ni, an.get("equity") or [], pct=True, positive_den=True))

    ta = _clean(an.get("total_assets") or [])
    cl = _clean(an.get("current_liabilities") or [])
    cap_emp = [None if (a is None or c is None) else a - c for a, c in zip(ta, cl)]
    m["roce"] = _split(_series(an.get("ebit") or [], cap_emp, pct=True, positive_den=True))

    eq = _clean(an.get("equity") or [])
    debt = _clean(an.get("total_debt") or []) or [None] * len(eq)
    de: list[float | None] = []
    for d, e in zip(debt, eq):
        if e is None:
            de.append(None)
        elif e <= 0:
            de.append(99.0)          # negative equity: hard fail
        else:
            de.append((d or 0.0) / e)  # no debt line reported = debt-free
    m["debt_equity"] = _split(de)

    m["current_ratio"] = _split(_series(an.get("current_assets") or [], cl, positive_den=True))

    ebit = _clean(an.get("ebit") or [])
    intr = _clean(an.get("interest_expense") or []) or [None] * len(ebit)
    cover: list[float | None] = []
    for e, i in zip(ebit, intr):
        if e is None:
            cover.append(None)
        elif i is None or i == 0:
            cover.append(_COVER_CAP if e > 0 else None)
        else:
            cover.append(min(e / abs(i), _COVER_CAP))
    m["interest_cover"] = _split(cover)

    m["roa"] = _split(_series(ni, an.get("total_assets") or [], pct=True, positive_den=True))

    pe = raw.get("pe")
    pg = m["profit_growth"].baseline
    peg = pe / pg if (pe is not None and pe > 0 and pg is not None and pg > 0) else None
    m["valuation_peg"] = MetricValue(None, peg)
    return m


# --- score ------------------------------------------------------------------
def pair_points(v: MetricValue, ok: Callable[[float], bool], higher_is_better: bool = True) -> float | None:
    if v.baseline is None or v.latest is None:
        return None
    pts = 0.5 if (ok(v.baseline) and ok(v.latest)) else 0.0
    better = v.latest >= v.baseline if higher_is_better else v.latest <= v.baseline
    if ok(v.latest) and better:
        pts += 0.5
    return pts


def peg_points(v: MetricValue) -> float | None:
    if v.latest is None:
        return None
    return 1.0 if v.latest <= PEG_FULL else 0.5 if v.latest <= PEG_HALF else 0.0


def band_for(score: float) -> str:
    for cut, name in BANDS:
        if score >= cut:
            return name
    return "Avoid"


def score_metrics(m: dict[str, MetricValue], kind: str) -> ScoreResult:
    rules: dict[str, Callable[[MetricValue], float | None]] = {
        "sales_growth": lambda v: pair_points(v, lambda x: x >= SALES_GROWTH_MIN),
        "profit_growth": lambda v: pair_points(v, lambda x: x >= PROFIT_GROWTH_MIN),
        "opm": lambda v: pair_points(v, lambda x: x >= OPM_MIN),
        "roe": lambda v: pair_points(v, lambda x: x >= ROE_MIN),
        "roce": lambda v: pair_points(v, lambda x: x >= ROCE_MIN),
        "debt_equity": lambda v: pair_points(v, lambda x: x <= DE_MAX, higher_is_better=False),
        "current_ratio": lambda v: pair_points(v, lambda x: x >= CURRENT_RATIO_MIN),
        "interest_cover": lambda v: pair_points(v, lambda x: x >= INTEREST_COVER_MIN),
        "valuation_peg": peg_points,
    }
    roa_min = ROA_MIN if kind == "non_financial" else ROA_MIN_BANK if kind == "bank" else ROA_MIN_OTHER_FIN
    rules["roa"] = lambda v: pair_points(v, lambda x: x >= roa_min)

    names = NON_FIN_METRICS if kind == "non_financial" else FIN_METRICS
    points: dict[str, float | None] = {}
    values: dict[str, dict] = {}
    for name in names:
        v = m.get(name, MetricValue(None, None))
        points[name] = rules[name](v)
        values[name] = {"baseline": _r(v.baseline), "latest": _r(v.latest)}
    total = sum(p for p in points.values() if p is not None)
    score = round(total / len(names) * 10, 1)
    coverage = sum(1 for p in points.values() if p is not None)
    notes = []
    if coverage < len(names):
        missing = [METRIC_LABELS[k] for k, p in points.items() if p is None]
        notes.append("No data: " + ", ".join(missing))
    return ScoreResult(score=score, band=band_for(score), kind=kind, points=points,
                       values=values, coverage=coverage, of=len(names), notes=notes)


def score_raw(raw: dict) -> ScoreResult:
    kind = classify(raw.get("sector"), raw.get("industry"))
    return score_metrics(derive_metrics(raw), kind)


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 2)
