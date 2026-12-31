import { Link } from "react-router-dom";
import { useOverview } from "@/api/hooks";
import type { OverviewAlgo, OverviewStrategy } from "@/api/overviewTypes";
import { PageHeader } from "@/components/PageHeader";
import { StatusBadge } from "@/components/StatusBadge";
import { Loading, ErrorState } from "@/components/States";
import { formatIST, pnlSign, relativeAge } from "@/lib/format";
import {
  Donut, EquityChart, Gauge, IntradayChart, MonthHeatmap, Sparkline, StrategyBars, compactINR,
} from "@/components/overview/OverviewCharts";

function Card({ label, value, sub, tone, to }: { label: string; value: string; sub?: string; tone?: string; to?: string }) {
  const body = (
    <>
      <span className="label">{label}{to && <span className="ov-go" aria-hidden="true"> ›</span>}</span>
      <span className={`value ${tone ?? ""}`}>{value}</span>
      {sub && <span className="sub">{sub}</span>}
    </>
  );
  return to ? (
    <Link to={to} className="card stat ov-link" title="Open the Fleet board: today's P&L for every algo">{body}</Link>
  ) : (
    <div className="card stat">{body}</div>
  );
}

function short(algo: string): string {
  const m: Record<string, string> = {
    NiftyEdgePortfolio: "NEP", SensexEdgePortfolio: "SEP", MCX_Gold_Trend: "MCX Trend", MCX_Gold_Straddle: "MCX Straddle",
    NiftyPositionTrade: "NPT", ETF_Momentum: "ETF Momentum", Stock_Momentum: "Stock Momentum",
  };
  return m[algo] ?? algo;
}

function daysAgo(ts: string | null): string {
  if (!ts) return "—";
  const d = new Date(ts.replace(" ", "T") + "+05:30");
  if (Number.isNaN(d.getTime())) return ts;
  const days = Math.floor((Date.now() - d.getTime()) / 86400000);
  if (days <= 0) return ts.slice(11, 16) || "today";
  return days === 1 ? "yesterday" : `${days} days ago`;
}

function AlgoCard({ a }: { a: OverviewAlgo }) {
  const pc = a.health?.position_check;
  const pcText = pc === "OK" ? "positions match broker" : pc === "MISMATCH" ? "POSITION MISMATCH" : pc === "UNAVAILABLE"
    ? "broker positions unavailable" : pc === "PAPER" ? "paper (broker not checked)" : null;
  return (
    <div className={`card ov-algo ${a.stale && a.status === "RUNNING" ? "ov-warn" : ""}`}>
      <div className="ov-algo-head">
        <span className="ov-algo-name" title={`${a.algo} on ${a.server}`}>{short(a.algo)}</span>
        <StatusBadge status={a.status} />
      </div>
      <div className="ov-algo-nums">
        <div><span className="ov-k">Day</span><span className={pnlSign(a.day_realised)}>{compactINR(a.day_realised)}</span></div>
        <div><span className="ov-k">Open</span><span className={pnlSign(a.live_open)}>{a.live_open == null ? "—" : compactINR(a.live_open)}</span></div>
        <div><span className="ov-k">MTD</span><span className={pnlSign(a.mtd)}>{compactINR(a.mtd)}</span></div>
      </div>
      <div className="ov-algo-foot">
        {a.trading_mode && <span className={`badge ${a.trading_mode === "LIVE" ? "live" : "paper"}`}>{a.trading_mode}</span>}
        <span>{a.strategies ? `${a.open_legs} open leg${a.open_legs === 1 ? "" : "s"}` : `${a.running_lots ?? "—"} lots`}</span>
        <span className={a.stale ? "neg" : ""}>♥ {relativeAge(a.last_heartbeat)}</span>
      </div>
      {pcText && <div className={`ov-algo-pc ${pc === "MISMATCH" || pc === "UNAVAILABLE" ? "neg" : ""}`}>{pcText}</div>}
    </div>
  );
}

function ExpectedBar({ s }: { s: OverviewStrategy }) {
  if (s.expected_to_date == null || s.expected_to_date <= 0) return <span className="ov-dim">—</span>;
  const r = s.mtd / s.expected_to_date;
  const w = Math.max(0, Math.min(1, r / 1.5));
  const tone = r >= 0.8 ? "var(--pos)" : r >= 0 ? "var(--warn)" : "var(--neg)";
  return (
    <div className="ov-exp" title={`Month to date ${compactINR(s.mtd)} vs backtest ${compactINR(s.expected_to_date)} so far this month (${compactINR(s.expected_month)} a month)`}>
      <div className="ov-exp-track"><div style={{ width: `${Math.round(w * 100)}%`, background: tone }} /><span className="ov-exp-mark" /></div>
      <span className="ov-dim">{compactINR(s.expected_to_date)}</span>
    </div>
  );
}

export function OverviewPage() {
  const q = useOverview();
  if (q.isLoading) return <Loading />;
  if (q.isError || !q.data) return <ErrorState error={q.error} onRetry={q.refetch} />;
  const o = q.data;
  const t = o.totals;
  const mode = o.mode.length === 1 ? o.mode[0] : o.mode.length ? "MIXED" : null;

  const bars = o.strategies.map((s) => ({ label: s.strategy ? `${short(s.algo)} ${s.strategy}` : short(s.algo), value: s.today }));
  const risky = o.algos.filter((a) => a.risk && a.risk.daily_loss_limit);
  const alerts: string[] = [];
  for (const a of o.algos) {
    if (a.status === "RUNNING" && a.stale) alerts.push(`${short(a.algo)}: no heartbeat for ${relativeAge(a.last_heartbeat)}`);
    if (a.status === "ERROR") alerts.push(`${short(a.algo)}: ERROR`);
    if (a.health?.position_check === "MISMATCH") alerts.push(`${short(a.algo)}: broker positions do not match the algo`);
    if (a.health?.position_check === "UNAVAILABLE") alerts.push(`${short(a.algo)}: broker positions could not be read`);
    if (a.health?.pending_orders) alerts.push(`${short(a.algo)}: ${a.health.pending_orders} order(s) from before a restart need a check`);
    if (a.health?.blocked) alerts.push(`${short(a.algo)}: new entries blocked today`);
  }

  return (
    <>
      <PageHeader
        title="Portfolio Overview"
        description={`All algos at a glance · updated ${formatIST(o.as_of)} · booked figures are after charges`}
      />
      <div className="ov-top">
        {mode && <span className={`badge ${mode === "LIVE" ? "live" : "paper"}`}>{mode}</span>}
        <span className="ov-dim">{o.day}</span>
      </div>

      <div className="grid ov-cards">
        <Card label="Day P&L (booked)" value={compactINR(t.day_realised)} tone={pnlSign(t.day_realised)} sub="closed trades, after charges" to="/fleet" />
        <Card label="Live P&L (open)" value={compactINR(t.live_open)} tone={pnlSign(t.live_open)} sub="open positions right now" to="/fleet" />
        <Card label="Day total" value={compactINR(t.day_total)} tone={pnlSign(t.day_total)} sub="booked + open" to="/fleet" />
        <Card label="Month to date" value={compactINR(t.mtd)} tone={pnlSign(t.mtd)} sub={`${t.win_days_mtd} of ${t.days_mtd} days positive`} />
        <Card label="From peak" value={compactINR(t.from_peak)} tone={t.from_peak < 0 ? "neg" : undefined} sub={`worst fall ${compactINR(t.worst_fall)} · YTD ${compactINR(t.ytd)}`} />
      </div>

      {alerts.length > 0 && (
        <div className="card ov-alerts" role="alert">
          {alerts.map((a) => <div key={a}>⚠ {a}</div>)}
        </div>
      )}

      <div className="grid ov-algos">
        {o.algos.filter((a) => a.enabled).map((a) => <AlgoCard key={`${a.algo}|${a.server}`} a={a} />)}
      </div>

      <div className="grid ov-split">
        <div className="card"><h3>Today — combined P&L</h3><IntradayChart points={o.intraday} /></div>
        <div className="card"><h3>Today by strategy</h3><StrategyBars items={bars} /></div>
      </div>

      <div className="card ov-section">
        <h3>Strategies</h3>
        <div className="table-wrap">
          <table className="data">
            <thead>
              <tr>
                <th>Strategy</th>
                <th>Last 30 days</th>
                <th className="num">Open</th>
                <th className="num">Today</th>
                <th className="num">MTD</th>
                <th className="num">YTD</th>
                <th title="Month to date against the backtest's expectation for the days so far this month">vs backtest</th>
                <th>Last entry</th>
              </tr>
            </thead>
            <tbody>
              {o.strategies.length === 0 && (
                <tr><td colSpan={8} className="ov-dim">No strategy data yet — the algos start reporting on their next run.</td></tr>
              )}
              {o.strategies.map((s) => (
                <tr key={`${s.algo}|${s.server}|${s.strategy}`}>
                  <td><span className="ov-dim">{short(s.algo)}</span> {s.strategy ?? "(whole algo)"}</td>
                  <td><Sparkline values={s.last30} /></td>
                  <td className={`num ${pnlSign(s.open_mtm)}`}>
                    {s.open_legs ? `${s.open_legs} · ` : ""}{s.open_mtm == null || (s.open_legs === 0 && s.open_mtm === 0) ? "—" : compactINR(s.open_mtm)}
                  </td>
                  <td className={`num ${pnlSign(s.today)}`}>{s.today ? compactINR(s.today) : "—"}</td>
                  <td className={`num ${pnlSign(s.mtd)}`}>{compactINR(s.mtd)}</td>
                  <td className={`num ${pnlSign(s.ytd)}`}>{compactINR(s.ytd)}</td>
                  <td><ExpectedBar s={s} /></td>
                  <td className="ov-dim">{daysAgo(s.last_entry)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="grid ov-split">
        <div className="card"><h3>Cumulative booked P&L</h3><EquityChart equity={o.equity} /></div>
        <div className="card"><h3>Who made this month's profit</h3><Donut items={o.share_mtd.map((s) => ({ label: short(s.algo), value: s.mtd }))} /></div>
      </div>

      <div className="grid ov-split">
        <div className="card"><h3>Month by month</h3><MonthHeatmap months={o.months} rows={o.month_grid.map((g) => ({ algo: short(g.algo), months: g.months }))} /></div>
        <div className="card">
          <h3>Risk</h3>
          {risky.length === 0 && <div className="ov-empty">No risk figures reported yet.</div>}
          {risky.map((a) => {
            const r = a.risk!;
            const loss = r.day_pnl != null && r.daily_loss_limit ? Math.max(0, -r.day_pnl) / r.daily_loss_limit : null;
            const dd = r.dd_now != null && r.dd_stop ? Math.max(0, -r.dd_now) / r.dd_stop : null;
            return (
              <div key={a.algo} className="ov-gauges">
                <Gauge pct={loss} label={`${short(a.algo)} daily loss limit`} sub={`${compactINR(r.day_pnl)} of −₹${(r.daily_loss_limit! / 1000).toFixed(0)}k`} />
                <Gauge pct={dd} label={`${short(a.algo)} drawdown stop`} sub={`${compactINR(r.dd_now)} of −₹${((r.dd_stop ?? 0) / 1000).toFixed(0)}k`} />
              </div>
            );
          })}
          {alerts.length === 0 && <div className="ov-ok">✓ All running algos healthy</div>}
        </div>
      </div>
    </>
  );
}
