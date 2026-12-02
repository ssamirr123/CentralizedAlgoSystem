import { Fragment, useEffect, useMemo, useState } from "react";
import { PageHeader } from "@/components/PageHeader";
import { EmptyState, ErrorState, Loading } from "@/components/States";
import { StatusBadge } from "@/components/StatusBadge";
import { currencySymbol, formatIST, formatNumber, pnlSign } from "@/lib/format";
import {
  useLatestScan,
  useScan,
  useScanHistory,
  useStocksResearchConfig,
  useSubmitScan,
} from "@/api/stocksResearchHooks";
import { isTerminal } from "@/api/stocksResearchTypes";
import type { ScanResultRow, ScanRun, StockMarket } from "@/api/stocksResearchTypes";

const BAND_CLASS: Record<string, string> = {
  Exceptional: "running",
  Excellent: "running",
  Good: "stopped",
  Avoid: "error",
};

const STAGE_LABEL: Record<string, string> = {
  UNIVERSE: "Loading stock list",
  PRICES: "Price, volume & RSI",
  FUNDAMENTALS: "Scoring fundamentals",
  DONE: "Done",
};

function parseTickers(text: string): string[] {
  return Array.from(new Set(text.split(/[\s,]+/).map((t) => t.trim().toUpperCase()).filter(Boolean)));
}

function fmt(v: number | null | undefined, d = 1, suffix = ""): string {
  return v == null || Number.isNaN(v) ? "—" : `${v.toFixed(d)}${suffix}`;
}

function pointClass(p: number | null | undefined): string {
  return p == null ? "zero" : p >= 1 ? "pos" : p > 0 ? "" : "neg";
}

export function StocksResearchEnginePage() {
  const config = useStocksResearchConfig();
  const [market, setMarket] = useState<StockMarket>("NSE");
  const [tickerText, setTickerText] = useState("");
  const [minScore, setMinScore] = useState(6.5);
  const [volMult, setVolMult] = useState(2);
  const [rsiMin, setRsiMin] = useState(50);
  const [activeScanId, setActiveScanId] = useState<string | null>(null);
  const [viewScanId, setViewScanId] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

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

  async function runScan() {
    setFormError(null);
    const tickers = parseTickers(tickerText);
    if (market === "US" && tickers.length === 0) {
      setFormError("Enter at least one US ticker, e.g. AAPL, MSFT, JPM.");
      return;
    }
    try {
      const res = await submit.mutateAsync({
        market,
        tickers: market === "US" ? tickers : [],
        min_score: minScore,
        volume_multiple: volMult,
        rsi_min: rsiMin,
      });
      setViewScanId(null);
      setActiveScanId(res.run.scan_id);
      if (!res.created) setFormError("A scan for this market is already running — showing its progress.");
    } catch (e) {
      setFormError(e instanceof Error ? e.message : "Could not start the scan");
    }
  }

  const sched = config.data?.schedule;
  const results = shown?.status === "COMPLETED" ? shown.results ?? [] : [];
  const funnel = shown?.funnel;
  const labels = config.data?.metric_labels ?? {};

  const tiles = useMemo(
    () =>
      funnel
        ? [
            { label: "UNIVERSE", value: funnel.universe, sub: `${funnel.with_prices ?? 0} with prices` },
            { label: `VOLUME > ${shown?.params.volume_multiple ?? 2}×`, value: funnel.volume_pass },
            { label: `RSI > ${shown?.params.rsi_min ?? 50}`, value: funnel.rsi_pass },
            { label: "BOTH", value: funnel.technical_pass, sub: `${funnel.scored ?? 0} scored` },
            { label: `SCORE ≥ ${shown?.params.min_score ?? 6.5}`, value: funnel.score_pass, sub: "final list" },
          ]
        : [],
    [funnel, shown],
  );

  return (
    <>
      <PageHeader
        title="Stocks Research Engine"
        description="Fundamentals score ≥ 6.5, volume spike above 2× the 20-day average, and RSI(14) above 50. The list is ranked by score, then volume ratio."
      />

      <div className="card" style={{ marginBottom: 14 }}>
        <div className="toolbar">
          <div className="field" style={{ marginBottom: 0 }}>
            <label>Market</label>
            <div className="session-tabs" style={{ marginBottom: 0 }} role="group" aria-label="Market">
              {(["NSE", "US"] as StockMarket[]).map((m) => (
                <button
                  key={m}
                  type="button"
                  className={market === m ? "primary" : ""}
                  aria-pressed={market === m}
                  onClick={() => {
                    setMarket(m);
                    setViewScanId(null);
                    setExpanded(null);
                  }}
                >
                  {m === "NSE" ? "India · Nifty 500" : "US · your tickers"}
                </button>
              ))}
            </div>
          </div>
          {market === "US" && (
            <div className="field" style={{ marginBottom: 0, flex: 1, minWidth: 260 }}>
              <label htmlFor="sre-tickers">US tickers (comma or space separated, max 100)</label>
              <input
                id="sre-tickers"
               
                placeholder="AAPL, MSFT, JPM, XOM"
                value={tickerText}
                onChange={(e) => setTickerText(e.target.value)}
                style={{ width: "100%" }}
              />
            </div>
          )}
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="sre-score">Min score</label>
            <input id="sre-score" type="number" step="0.5" min={0} max={10} value={minScore}
              onChange={(e) => setMinScore(Number(e.target.value))} style={{ width: 80 }} />
          </div>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="sre-vol">Volume ×</label>
            <input id="sre-vol" type="number" step="0.5" min={0.5} value={volMult}
              onChange={(e) => setVolMult(Number(e.target.value))} style={{ width: 80 }} />
          </div>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="sre-rsi">RSI above</label>
            <input id="sre-rsi" type="number" step="1" min={0} max={100} value={rsiMin}
              onChange={(e) => setRsiMin(Number(e.target.value))} style={{ width: 80 }} />
          </div>
          <button type="button" className="primary" onClick={runScan} disabled={submit.isPending || !!running}>
            {running ? "Scanning…" : "Run scan"}
          </button>
        </div>
        {formError && <div className="form-error">{formError}</div>}
        <div className="inline-note" style={{ marginTop: 8 }}>
          {sched?.enabled
            ? `Scheduled: NSE daily at ${sched.nse_run_time_ist} IST (Mon–Fri)` +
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
          <div className="inline-note" style={{ marginBottom: 8 }}>
            {shown.market} scan · {shown.trigger === "SCHEDULED" ? "scheduled" : `run by ${shown.requested_by ?? "—"}`} ·
            finished {formatIST(shown.completed_at)} · price bar {funnel.bar_date ?? "—"}
            {viewScanId && (
              <>
                {" · "}
                <button type="button" className="detail-back" style={{ display: "inline", margin: 0 }} onClick={() => setViewScanId(null)}>
                  back to latest
                </button>
              </>
            )}
          </div>
          <div className="stat-tiles">
            {tiles.map((t) => (
              <div className="stat-tile" key={t.label}>
                <div className="stat-tile-label">{t.label}</div>
                <div className="stat-tile-value">{formatNumber(t.value ?? null)}</div>
                {t.sub && <div className="stat-tile-sub">{t.sub}</div>}
              </div>
            ))}
          </div>
        </>
      )}

      {latest.isLoading && !shown ? (
        <Loading />
      ) : !shown ? (
        <EmptyState>No {market} scan yet. Press “Run scan” to build the first list.</EmptyState>
      ) : shown.status === "COMPLETED" && results.length === 0 ? (
        <EmptyState>No stock passed all three rules in this scan.</EmptyState>
      ) : results.length > 0 ? (
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th>#</th>
                <th>Ticker</th>
                <th style={{ textAlign: "right" }}>Price</th>
                <th style={{ textAlign: "right" }}>Chg %</th>
                <th style={{ textAlign: "right" }}>P/E</th>
                <th style={{ textAlign: "right" }}>Score</th>
                <th>Band</th>
                <th style={{ textAlign: "right" }}>Vol ratio</th>
                <th style={{ textAlign: "right" }}>RSI</th>
                <th>Sector</th>
              </tr>
            </thead>
            <tbody>
              {results.map((r: ScanResultRow) => (
                <Fragment key={r.yahoo_symbol}>
                  <tr
                    onClick={() => setExpanded(expanded === r.yahoo_symbol ? null : r.yahoo_symbol)}
                    style={{ cursor: "pointer" }}
                    title="Click for the score breakdown"
                  >
                    <td>{r.rank}</td>
                    <td>
                      <strong>{r.ticker}</strong>
                      <div className="zero" style={{ fontSize: 11.5 }}>{r.name ?? ""}</div>
                    </td>
                    <td className="num">
                      {currencySymbol(r.currency)}
                      {r.price.toLocaleString("en-IN", { maximumFractionDigits: 2 })}
                    </td>
                    <td className={`num ${pnlSign(r.change_pct)}`}>{fmt(r.change_pct, 2, "%")}</td>
                    <td className="num">{fmt(r.pe, 1)}</td>
                    <td className="num">
                      <strong>{r.score.toFixed(1)}</strong>
                      <span className="zero"> ({r.coverage}/{r.metrics_of})</span>
                    </td>
                    <td>
                      <span className={`badge ${BAND_CLASS[r.band] ?? "unknown"}`}>{r.band}</span>
                    </td>
                    <td className="num">{r.volume_ratio.toFixed(2)}×</td>
                    <td className="num">{r.rsi.toFixed(1)}</td>
                    <td className="zero">{r.sector ?? "—"}</td>
                  </tr>
                  {expanded === r.yahoo_symbol && (
                    <tr>
                      <td colSpan={10} style={{ whiteSpace: "normal", background: "var(--bg-elev-2)" }}>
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
                              <span className={pointClass(p)}>{p == null ? "n/a" : p}</span>
                            </Fragment>
                          ))}
                        </div>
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
            </tbody>
          </table>
        </div>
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
                <th>Trigger</th>
                <th>Status</th>
                <th style={{ textAlign: "right" }}>Results</th>
                <th>Rules</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(history.data ?? []).map((h) => (
                <tr key={h.scan_id}>
                  <td>{formatIST(h.created_at)}</td>
                  <td>{h.trigger === "SCHEDULED" ? "Scheduled" : h.requested_by ?? "Manual"}</td>
                  <td><StatusBadge status={h.status} /></td>
                  <td className="num">{h.status === "COMPLETED" ? h.result_count : "—"}</td>
                  <td className="zero">
                    score ≥ {h.params.min_score} · vol &gt; {h.params.volume_multiple}× · RSI &gt; {h.params.rsi_min}
                    {h.params.tickers?.length ? ` · ${h.params.tickers.length} tickers` : ""}
                  </td>
                  <td>
                    {h.status === "COMPLETED" && (
                      <button type="button" className="sm" onClick={() => { setViewScanId(h.scan_id); setExpanded(null); }}>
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
