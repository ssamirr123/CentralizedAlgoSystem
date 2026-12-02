import { Fragment, useEffect, useMemo, useState } from "react";
import { PageHeader } from "@/components/PageHeader";
import { EmptyState, ErrorState, Loading } from "@/components/States";
import { StatusBadge } from "@/components/StatusBadge";
import { TickerPicker, type PickedStock } from "@/components/stocks-research/TickerPicker";
import { currencySymbol, formatIST, formatNumber, pnlSign } from "@/lib/format";
import {
  useLatestScan,
  useScan,
  useScanHistory,
  useStocksResearchConfig,
  useSubmitScan,
} from "@/api/stocksResearchHooks";
import { isTerminal } from "@/api/stocksResearchTypes";
import type { ScanResultRow, ScanRun, ScanUniverse, StockMarket } from "@/api/stocksResearchTypes";

const STAGE_LABEL: Record<string, string> = {
  UNIVERSE: "Loading stock list",
  PRICES: "Price, volume & RSI",
  FUNDAMENTALS: "Scoring fundamentals",
  DONE: "Done",
};

/** Metric grid columns, in the scorecard's order, with 3-letter headers. */
const METRIC_COLS: { key: string; short: string }[] = [
  { key: "sales_growth", short: "Sal" },
  { key: "profit_growth", short: "Prf" },
  { key: "opm", short: "OPM" },
  { key: "roe", short: "ROE" },
  { key: "roce", short: "RCE" },
  { key: "debt_equity", short: "D/E" },
  { key: "current_ratio", short: "CR" },
  { key: "interest_cover", short: "Int" },
  { key: "valuation_peg", short: "PEG" },
  { key: "roa", short: "ROA" },
];

const BANDS: { name: string; range: string }[] = [
  { name: "Exceptional", range: "≥ 8.5" },
  { name: "Excellent", range: "7 – 8.5" },
  { name: "Good", range: "6.5 – 7" },
  { name: "Avoid", range: "< 6.5" },
];

type Filter = "All" | "Passes all rules" | "Non-financial" | "Bank" | "Other financial";
const FILTERS: Filter[] = ["All", "Passes all rules", "Non-financial", "Bank", "Other financial"];

type SortKey = "rank" | "ticker" | "sector" | "score" | "pe" | "price" | "change_pct" | "volume_ratio" | "rsi" | `m:${string}`;

function fmt(v: number | null | undefined, d = 1, suffix = ""): string {
  return v == null || Number.isNaN(v) ? "—" : `${v.toFixed(d)}${suffix}`;
}

function cellClass(p: number | null | undefined): string {
  return p == null ? "mcell na" : p >= 1 ? "mcell m1" : p > 0 ? "mcell m05" : "mcell m0";
}

function passedAll(r: ScanResultRow): boolean {
  return r.passed_all ?? true; // older scans only ever stored full passes
}

function Mark({ ok }: { ok: boolean | undefined }) {
  if (ok == null) return null;
  return <span className={`rule-mark ${ok ? "pos" : "neg"}`}>{ok ? "✓" : "✗"}</span>;
}

export function StocksResearchEnginePage() {
  const config = useStocksResearchConfig();
  const [market, setMarket] = useState<StockMarket>("NSE");
  const [nseUniverse, setNseUniverse] = useState<ScanUniverse>("NIFTY500");
  const [picked, setPicked] = useState<Record<StockMarket, PickedStock[]>>({ NSE: [], US: [] });
  const [showAll, setShowAll] = useState(true);
  const [minScore, setMinScore] = useState(6.5);
  const [volMult, setVolMult] = useState(2);
  const [rsiMin, setRsiMin] = useState(50);
  const [activeScanId, setActiveScanId] = useState<string | null>(null);
  const [viewScanId, setViewScanId] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("All");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<{ key: SortKey; asc: boolean }>({ key: "rank", asc: true });

  useEffect(() => {
    const d = config.data?.defaults;
    if (d) {
      setMinScore(d.min_score);
      setVolMult(d.volume_multiple);
      setRsiMin(d.rsi_min);
    }
  }, [config.data]);

  const submit = useSubmitScan();
  const active = useScan(activeScanId);
  const viewed = useScan(viewScanId);
  const latest = useLatestScan(market);
  const history = useScanHistory(market);

  const running = active.data && !isTerminal(active.data.status) ? active.data : null;
  const shown: ScanRun | null | undefined = viewScanId
    ? viewed.data
    : active.data && isTerminal(active.data.status) && active.data.market === market
      ? active.data
      : latest.data;

  useEffect(() => {
    if (active.data && isTerminal(active.data.status)) {
      latest.refetch();
      history.refetch();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active.data?.status]);

  const custom = market === "US" || nseUniverse === "CUSTOM";
  const maxTickers = config.data?.markets.find((m) => m.id === market)?.max_tickers ?? 100;

  async function runScan() {
    setFormError(null);
    const tickers = picked[market].map((p) => p.ticker);
    if (custom && tickers.length === 0) {
      setFormError(`Search and add at least one ${market} stock, e.g. ${market === "NSE" ? "Reliance, TCS" : "Apple, MSFT"}.`);
      return;
    }
    try {
      const res = await submit.mutateAsync({
        market,
        universe: custom ? "CUSTOM" : "NIFTY500",
        tickers: custom ? tickers : [],
        show_all: custom && showAll,
        min_score: minScore,
        volume_multiple: volMult,
        rsi_min: rsiMin,
      });
      setViewScanId(null);
      setExpanded(null);
      setFilter("All");
      setActiveScanId(res.run.scan_id);
      if (!res.created) setFormError("A scan for this market is already running — showing its progress.");
    } catch (e) {
      setFormError(e instanceof Error ? e.message : "Could not start the scan");
    }
  }

  const sched = config.data?.schedule;
  const labels = config.data?.metric_labels ?? {};
  const allRows = useMemo(() => (shown?.status === "COMPLETED" ? shown.results ?? [] : []), [shown]);
  const funnel = shown?.funnel;
  const showMarks = allRows.some((r) => r.passes);

  const bandCounts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const r of allRows) c[r.band] = (c[r.band] ?? 0) + 1;
    return c;
  }, [allRows]);
  const avgScore = allRows.length ? allRows.reduce((a, r) => a + r.score, 0) / allRows.length : null;

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const out = allRows.filter((r) => {
      if (filter === "Passes all rules" && !passedAll(r)) return false;
      if (filter === "Non-financial" && r.kind !== "non_financial") return false;
      if (filter === "Bank" && r.kind !== "bank") return false;
      if (filter === "Other financial" && r.kind !== "financial") return false;
      if (q && !`${r.ticker} ${r.name ?? ""} ${r.sector ?? ""}`.toLowerCase().includes(q)) return false;
      return true;
    });
    const val = (r: ScanResultRow): number | string => {
      if (sort.key.startsWith("m:")) return r.points[sort.key.slice(2)] ?? -1;
      const v = r[sort.key as keyof ScanResultRow];
      return typeof v === "number" || typeof v === "string" ? v : sort.asc ? Infinity : -Infinity;
    };
    return [...out].sort((a, b) => {
      const x = val(a);
      const y = val(b);
      const c = typeof x === "string" && typeof y === "string" ? x.localeCompare(y) : (x as number) - (y as number);
      return sort.asc ? c : -c;
    });
  }, [allRows, filter, query, sort]);

  function sortBy(key: SortKey) {
    setSort((s) =>
      s.key === key ? { key, asc: !s.asc } : { key, asc: ["rank", "ticker", "sector", "pe"].includes(key) },
    );
  }
  const arrow = (key: SortKey) => (sort.key === key ? (sort.asc ? " ▲" : " ▼") : "");
  const Th = ({ k, children, right, title }: { k: SortKey; children: React.ReactNode; right?: boolean; title?: string }) => (
    <th className={`sortable ${right ? "r" : ""}`} onClick={() => sortBy(k)} title={title}>
      {children}
      {arrow(k)}
    </th>
  );

  return (
    <>
      <PageHeader
        title="Stocks Research Engine"
        description="Fundamentals score ≥ 6.5, volume above 2× the 20-day average, and RSI(14) above 50. Results are ranked by score, then volume ratio."
      />

      <div className="card" style={{ marginBottom: 14 }}>
        <div className="toolbar">
          <div className="field" style={{ marginBottom: 0 }}>
            <label>Market</label>
            <div className="pill-row" role="group" aria-label="Market">
              {(["NSE", "US"] as StockMarket[]).map((m) => (
                <button
                  key={m}
                  type="button"
                  className={`pill ${market === m ? "on" : ""}`}
                  aria-pressed={market === m}
                  onClick={() => {
                    setMarket(m);
                    setViewScanId(null);
                    setExpanded(null);
                    setFilter("All");
                  }}
                >
                  {m === "NSE" ? "India · NSE" : "US"}
                </button>
              ))}
            </div>
          </div>
          {market === "NSE" && (
            <div className="field" style={{ marginBottom: 0 }}>
              <label>Stocks</label>
              <div className="pill-row" role="group" aria-label="NSE stocks">
                {(
                  [
                    ["NIFTY500", "Nifty 500"],
                    ["CUSTOM", "Search stocks"],
                  ] as [ScanUniverse, string][]
                ).map(([u, label]) => (
                  <button
                    key={u}
                    type="button"
                    className={`pill ${nseUniverse === u ? "on" : ""}`}
                    aria-pressed={nseUniverse === u}
                    onClick={() => setNseUniverse(u)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
          )}
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="sre-score">Min score</label>
            <input id="sre-score" type="number" step="0.5" min={0} max={10} value={minScore}
              onChange={(e) => setMinScore(Number(e.target.value))} style={{ width: 76 }} />
          </div>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="sre-vol">Volume ×</label>
            <input id="sre-vol" type="number" step="0.5" min={0.5} value={volMult}
              onChange={(e) => setVolMult(Number(e.target.value))} style={{ width: 76 }} />
          </div>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="sre-rsi">RSI above</label>
            <input id="sre-rsi" type="number" step="1" min={0} max={100} value={rsiMin}
              onChange={(e) => setRsiMin(Number(e.target.value))} style={{ width: 76 }} />
          </div>
          <button type="button" className="primary" onClick={runScan} disabled={submit.isPending || !!running}>
            {running ? "Scanning…" : "Run scan"}
          </button>
        </div>

        {custom && (
          <div className="toolbar" style={{ marginBottom: 0 }}>
            <TickerPicker
              market={market}
              value={picked[market]}
              onChange={(v) => setPicked((p) => ({ ...p, [market]: v }))}
              max={maxTickers}
            />
            <label className="chk" style={{ alignSelf: "flex-start", marginTop: 10 }}>
              <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} />
              Show every searched stock, with ✓/✗ for each rule
            </label>
          </div>
        )}
        {formError && <div className="form-error">{formError}</div>}
        <div className="inline-note" style={{ marginTop: 10 }}>
          {sched?.enabled
            ? `Scheduled: Nifty 500 daily at ${sched.nse_run_time_ist} IST (Mon–Fri)` +
              (sched.us_watchlist.length ? `; US watchlist (${sched.us_watchlist.length}) at ${sched.us_run_time_ist} IST` : "") +
              "."
            : "Daily schedule is off (set STOCKS_RESEARCH_SCHEDULE_ENABLED=true on the server)."}
          {sched ? ` Fundamentals are cached for ${sched.fundamentals_ttl_days} days.` : ""}
        </div>
      </div>

      {running && (
        <div className="card" style={{ marginBottom: 14 }}>
          <div style={{ display: "flex", gap: 10, alignItems: "center", marginBottom: 8 }}>
            <StatusBadge status={running.status} />
            <span>{STAGE_LABEL[running.stage ?? ""] ?? running.stage ?? "Queued"}</span>
            {running.progress_total > 0 && (
              <span className="zero">
                {running.progress_done} / {running.progress_total}
              </span>
            )}
          </div>
          <div className="bar-track">
            <div
              className="bar-fill"
              style={{
                width: `${running.progress_total ? Math.round((running.progress_done / running.progress_total) * 100) : 5}%`,
                background: "var(--accent)",
              }}
            />
          </div>
        </div>
      )}

      {config.isError && <ErrorState error={config.error} onRetry={() => config.refetch()} />}

      {shown?.status === "FAILED" && (
        <div className="card" style={{ marginBottom: 14 }}>
          <StatusBadge status="FAILED" /> <span className="neg">{shown.error}</span>
        </div>
      )}

      {shown && funnel && (
        <>
          <div className="scan-meta">
            <span>
              <strong>{shown.market}</strong> ·{" "}
              {shown.params.universe === "CUSTOM" || shown.market === "US"
                ? `${shown.params.tickers?.length ?? 0} searched stocks`
                : "Nifty 500"}{" "}
              · {shown.trigger === "SCHEDULED" ? "scheduled" : `run by ${shown.requested_by ?? "—"}`} · finished{" "}
              {formatIST(shown.completed_at)} · price bar {funnel.bar_date ?? "—"}
            </span>
            {viewScanId && (
              <button type="button" className="sm ghost" onClick={() => setViewScanId(null)}>
                ← back to latest
              </button>
            )}
          </div>
          <div className="funnel">
            <span>Universe <b>{formatNumber(funnel.universe)}</b></span>›
            <span>Volume &gt; {shown.params.volume_multiple}× <b>{formatNumber(funnel.volume_pass ?? null)}</b></span>›
            <span>RSI &gt; {shown.params.rsi_min} <b>{formatNumber(funnel.rsi_pass ?? null)}</b></span>›
            <span>Both <b>{formatNumber(funnel.technical_pass ?? null)}</b></span>›
            <span>Score ≥ {shown.params.min_score} <b className="pos">{formatNumber(funnel.score_pass ?? null)}</b></span>
            {funnel.missing_prices && funnel.missing_prices.length > 0 && (
              <span className="neg" title={funnel.missing_prices.join(", ")}>
                · no price data: {funnel.missing_prices.slice(0, 6).join(", ")}
                {funnel.missing_prices.length > 6 ? "…" : ""}
              </span>
            )}
          </div>

          {allRows.length > 0 && (
            <div className="score-tiles">
              {BANDS.map((b) => (
                <div className={`score-tile band-${b.name}`} key={b.name}>
                  <b>{bandCounts[b.name] ?? 0}</b>
                  <span>
                    {b.name} ({b.range})
                  </span>
                </div>
              ))}
              <div className="score-tile">
                <b>{avgScore == null ? "—" : avgScore.toFixed(1)}</b>
                <span>Average score</span>
              </div>
            </div>
          )}
        </>
      )}

      {latest.isLoading && !shown ? (
        <Loading />
      ) : !shown ? (
        <EmptyState>No {market} scan yet. Press “Run scan” to build the first list.</EmptyState>
      ) : shown.status === "COMPLETED" && allRows.length === 0 ? (
        <EmptyState>No stock passed all three rules in this scan.</EmptyState>
      ) : allRows.length > 0 ? (
        <>
          <div className="pill-row" style={{ margin: "4px 0 12px" }}>
            {FILTERS.map((f) => (
              <button key={f} type="button" className={`pill ${filter === f ? "on" : ""}`} onClick={() => setFilter(f)}>
                {f}
              </button>
            ))}
            <input
              className="pill-search"
              placeholder="Search stock or sector"
              aria-label="Filter results"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <div className="table-wrap">
            <table className="data scorecard">
              <thead>
                <tr>
                  <Th k="rank">#</Th>
                  <Th k="ticker">Stock</Th>
                  <Th k="score" right>Score /10</Th>
                  <th>Band</th>
                  <Th k="price" right>Price</Th>
                  <Th k="change_pct" right>Chg %</Th>
                  <Th k="pe" right>P/E</Th>
                  <Th k="volume_ratio" right>Vol ratio</Th>
                  <Th k="rsi" right>RSI</Th>
                  {METRIC_COLS.map((c) => (
                    <Th key={c.key} k={`m:${c.key}`} title={labels[c.key] ?? c.key}>
                      {c.short}
                    </Th>
                  ))}
                  <Th k="sector">Sector</Th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <Fragment key={r.yahoo_symbol}>
                    <tr
                      className={passedAll(r) ? "" : "row-miss"}
                      onClick={() => setExpanded(expanded === r.yahoo_symbol ? null : r.yahoo_symbol)}
                      style={{ cursor: "pointer" }}
                      title="Click for the score breakdown"
                    >
                      <td>{passedAll(r) ? r.rank : <span className="zero">{r.rank}</span>}</td>
                      <td>
                        <strong>{r.ticker}</strong>
                        <div className="zero" style={{ fontSize: 11.5 }}>{r.name ?? ""}</div>
                      </td>
                      <td className="num">
                        <strong>{r.score.toFixed(1)}</strong>
                        <span className="zero"> ({r.coverage}/{r.metrics_of})</span>
                        {showMarks && <Mark ok={r.passes?.score} />}
                      </td>
                      <td>
                        <span className={`band-pill band-${r.band.replace(/\s/g, "")}`}>{r.band}</span>
                      </td>
                      <td className="num">
                        {currencySymbol(r.currency)}
                        {r.price.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
                      </td>
                      <td className={`num ${pnlSign(r.change_pct)}`}>{fmt(r.change_pct, 2, "%")}</td>
                      <td className="num">{fmt(r.pe, 1)}</td>
                      <td className="num">
                        {r.volume_ratio.toFixed(2)}×{showMarks && <Mark ok={r.passes?.volume} />}
                      </td>
                      <td className="num">
                        {r.rsi.toFixed(1)}
                        {showMarks && <Mark ok={r.passes?.rsi} />}
                      </td>
                      {METRIC_COLS.map((c) => {
                        const p = r.points[c.key];
                        const inScheme = c.key in r.points;
                        return (
                          <td key={c.key} className={inScheme ? cellClass(p) : "mcell na"}>
                            {inScheme ? (p == null ? "·" : p) : ""}
                          </td>
                        );
                      })}
                      <td className="zero" style={{ fontSize: 12 }}>{r.sector ?? "—"}</td>
                    </tr>
                    {expanded === r.yahoo_symbol && (
                      <tr>
                        <td colSpan={20} style={{ whiteSpace: "normal", background: "var(--bg-elev-2)" }}>
                          {Object.keys(r.points).length > 0 ? (
                            <div className="kv" style={{ gridTemplateColumns: "160px 90px 90px 60px", gap: "4px 14px" }}>
                              <strong>Metric</strong>
                              <strong>Baseline</strong>
                              <strong>Latest</strong>
                              <strong>Pts</strong>
                              {Object.entries(r.points).map(([k, p]) => (
                                <Fragment key={k}>
                                  <span>{labels[k] ?? k}</span>
                                  <span className="num">{fmt(r.values[k]?.baseline, 2)}</span>
                                  <span className="num">{fmt(r.values[k]?.latest, 2)}</span>
                                  <span className={p == null ? "zero" : p >= 1 ? "pos" : p > 0 ? "" : "neg"}>
                                    {p == null ? "n/a" : p}
                                  </span>
                                </Fragment>
                              ))}
                            </div>
                          ) : null}
                          <div className="inline-note" style={{ marginTop: 6 }}>
                            Volume {formatNumber(r.volume)} vs 20-day avg {formatNumber(r.avg_volume_20)} · bar {r.bar_date}
                            {r.kind !== "non_financial" ? " · financial company: scored on 5 metrics" : ""}
                            {r.notes.length ? ` · ${r.notes.join("; ")}` : ""}
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
                {rows.length === 0 && (
                  <tr>
                    <td colSpan={20} className="zero" style={{ textAlign: "center", padding: 20 }}>
                      No stock matches this filter.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="legend">
            <span className="mcell m1">1</span> both healthy and improving
            <span className="mcell m05">0.5</span> healthy, or improving
            <span className="mcell m0">0</span> fails
            <span className="mcell na">·</span> no data · blank = not scored for financials
          </div>
        </>
      ) : null}

      <h3 style={{ marginTop: 24 }}>Recent {market} scans</h3>
      {history.isError ? (
        <ErrorState error={history.error} onRetry={() => history.refetch()} />
      ) : (history.data ?? []).length === 0 ? (
        <EmptyState>No scans yet.</EmptyState>
      ) : (
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th>Started (IST)</th>
                <th>Stocks</th>
                <th>Trigger</th>
                <th>Status</th>
                <th style={{ textAlign: "right" }}>Passed</th>
                <th>Rules</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(history.data ?? []).map((h) => (
                <tr key={h.scan_id}>
                  <td>{formatIST(h.created_at)}</td>
                  <td>
                    {h.params.universe === "CUSTOM" || h.market === "US"
                      ? (h.params.tickers ?? []).slice(0, 4).join(", ") + ((h.params.tickers?.length ?? 0) > 4 ? "…" : "")
                      : "Nifty 500"}
                  </td>
                  <td>{h.trigger === "SCHEDULED" ? "Scheduled" : h.requested_by ?? "Manual"}</td>
                  <td><StatusBadge status={h.status} /></td>
                  <td className="num">{h.status === "COMPLETED" ? h.funnel?.score_pass ?? h.result_count : "—"}</td>
                  <td className="zero">
                    score ≥ {h.params.min_score} · vol &gt; {h.params.volume_multiple}× · RSI &gt; {h.params.rsi_min}
                  </td>
                  <td>
                    {h.status === "COMPLETED" && (
                      <button type="button" className="sm" onClick={() => { setViewScanId(h.scan_id); setExpanded(null); setFilter("All"); }}>
                        View
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <p className="inline-note" style={{ marginTop: 18 }}>
        A screen for further research, not investment advice. Fundamentals come from Yahoo Finance (about 4 annual
        years plus TTM) and are scored on the Master Method stage-1 checklist, adapted to that data. Banks and other
        financial companies are scored on 5 metrics. A volume spike measured during market hours uses a partial day.
      </p>
    </>
  );
}
