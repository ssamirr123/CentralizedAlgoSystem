// Small dependency-free SVG charts for the Overview page. Colours come from the theme variables
// (--pos / --neg / --warn / --accent / --text-dim / --border) so they follow index.css.

const POS = "var(--pos)";
const NEG = "var(--neg)";

/** ₹1.23L / ₹45.6k / ₹950, with a sign. */
export function compactINR(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return "—";
  const a = Math.abs(v);
  const sign = v < 0 ? "−" : v > 0 ? "+" : "";
  if (a >= 1e7) return `${sign}₹${(a / 1e7).toFixed(2)}Cr`;
  if (a >= 1e5) return `${sign}₹${(a / 1e5).toFixed(2)}L`;
  if (a >= 1e3) return `${sign}₹${(a / 1e3).toFixed(1)}k`;
  return `${sign}₹${Math.round(a)}`;
}

function extent(values: number[], padZero = true): [number, number] {
  let lo = Math.min(...values);
  let hi = Math.max(...values);
  if (padZero) {
    lo = Math.min(lo, 0);
    hi = Math.max(hi, 0);
  }
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  return [lo, hi];
}

export function Sparkline({ values, width = 110, height = 24 }: { values: number[]; width?: number; height?: number }) {
  if (!values.length) return null;
  const cum: number[] = [];
  values.reduce((s, v) => (cum.push(s + v), s + v), 0);
  const [lo, hi] = extent(cum);
  const x = (i: number) => (cum.length === 1 ? width / 2 : (i * width) / (cum.length - 1));
  const y = (v: number) => height - 2 - ((v - lo) / (hi - lo)) * (height - 4);
  const pts = cum.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const last = cum[cum.length - 1];
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width={width} height={height} role="img"
      aria-label={`Last 30 days, cumulative ${compactINR(last)}`}>
      <line x1={0} x2={width} y1={y(0)} y2={y(0)} stroke="var(--border)" strokeWidth={0.6} />
      <polyline fill="none" stroke={last >= 0 ? POS : NEG} strokeWidth={1.6} points={pts} />
    </svg>
  );
}

function hhmm(t: string): number {
  const [h, m] = t.split(":").map(Number);
  return h * 60 + m;
}

export function IntradayChart({ points }: { points: { t: string; total: number }[] }) {
  const W = 640, H = 200, L = 52, R = 10, T = 10, B = 24;
  if (!points.length) return <div className="ov-empty">No intraday points yet today — they appear once the algos report (every minute while running).</div>;
  const start = Math.min(555, hhmm(points[0].t));
  const end = Math.max(930, hhmm(points[points.length - 1].t));
  const vals = points.map((p) => p.total);
  const [lo, hi] = extent(vals);
  const x = (t: string) => L + ((hhmm(t) - start) / (end - start)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const line = points.map((p) => `${x(p.t).toFixed(1)},${y(p.total).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  const area = `${x(points[0].t)},${y(0)} ${line} ${x(last.t)},${y(0)}`;
  const color = last.total >= 0 ? POS : NEG;
  const ticks = [start, 720, 930, ...(end > 1000 ? [1050, 1410] : [])].filter((m) => m <= end);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img"
      aria-label={`Combined P&L today, now ${compactINR(last.total)} at ${last.t}`}>
      <line x1={L} x2={W - R} y1={y(0)} y2={y(0)} stroke="var(--border-strong)" strokeWidth={0.8} />
      {[hi, lo].filter((v) => v !== 0).map((v) => (
        <text key={v} x={L - 6} y={y(v) + 4} textAnchor="end" className="ov-axis">{compactINR(v)}</text>
      ))}
      <text x={L - 6} y={y(0) + 4} textAnchor="end" className="ov-axis">0</text>
      {ticks.map((m, i) => (
        <text key={m} x={L + ((m - start) / (end - start)) * (W - L - R)} y={H - 6}
          textAnchor={i === 0 ? "start" : m === end ? "end" : "middle"} className="ov-axis">
          {`${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`}
        </text>
      ))}
      <polygon points={area} fill={color} opacity={0.15} />
      <polyline points={line} fill="none" stroke={color} strokeWidth={2} />
      <circle cx={x(last.t)} cy={y(last.total)} r={3.5} fill={color} />
    </svg>
  );
}

export function EquityChart({ equity }: { equity: { date: string; cum: number; dd: number }[] }) {
  const W = 640, H = 230, L = 52, R = 10, T = 10, MID = 150, B = 22;
  if (equity.length < 2) return <div className="ov-empty">Not enough history yet — load it once with the backfill command.</div>;
  const n = equity.length;
  const [lo, hi] = extent(equity.map((e) => e.cum));
  const ddLo = Math.min(-1, ...equity.map((e) => e.dd));
  const x = (i: number) => L + (i / (n - 1)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (MID - T);
  const yd = (v: number) => MID + 20 + (v / ddLo) * (H - B - MID - 20);
  const line = equity.map((e, i) => `${x(i).toFixed(1)},${y(e.cum).toFixed(1)}`).join(" ");
  const dd = `${x(0)},${yd(0)} ` + equity.map((e, i) => `${x(i).toFixed(1)},${yd(e.dd).toFixed(1)}`).join(" ") + ` ${x(n - 1)},${yd(0)}`;
  const last = equity[n - 1];
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img"
      aria-label={`Cumulative booked P&L ${compactINR(last.cum)}; now ${compactINR(last.dd)} from the peak`}>
      <line x1={L} x2={W - R} y1={y(0)} y2={y(0)} stroke="var(--border-strong)" strokeWidth={0.8} />
      <text x={L - 6} y={y(hi) + 4} textAnchor="end" className="ov-axis">{compactINR(hi)}</text>
      <text x={L - 6} y={y(0) + 4} textAnchor="end" className="ov-axis">0</text>
      <polyline points={line} fill="none" stroke="var(--accent)" strokeWidth={2} />
      <text x={W - R} y={MID + 14} textAnchor="end" className="ov-axis">Fall from peak</text>
      <polygon points={dd} fill={NEG} opacity={0.35} />
      <text x={L - 6} y={yd(ddLo) + 4} textAnchor="end" className="ov-axis">{compactINR(ddLo)}</text>
      <text x={L} y={H - 4} className="ov-axis">{equity[0].date}</text>
      <text x={W - R} y={H - 4} textAnchor="end" className="ov-axis">{last.date}</text>
    </svg>
  );
}

export function StrategyBars({ items }: { items: { label: string; value: number }[] }) {
  const rows = items.filter((i) => i.value !== 0).sort((a, b) => b.value - a.value).slice(0, 10);
  if (!rows.length) return <div className="ov-empty">No booked P&L yet today.</div>;
  const W = 440, rowH = 24, labelW = 150, pad = 52, H = rows.length * rowH + 4;
  const max = Math.max(...rows.map((r) => Math.abs(r.value)));
  const neg = rows.some((r) => r.value < 0);
  const zero = neg ? labelW + pad + (W - labelW - 2 * pad) / 2 : labelW;
  const span = neg ? (W - labelW - 2 * pad) / 2 : W - labelW - pad;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img"
      aria-label={"Today by strategy: " + rows.map((r) => `${r.label} ${compactINR(r.value)}`).join(", ")}>
      <line x1={zero} x2={zero} y1={0} y2={H} stroke="var(--border-strong)" strokeWidth={0.8} />
      {rows.map((r, i) => {
        const w = (Math.abs(r.value) / max) * span;
        const yy = i * rowH + 4;
        return (
          <g key={r.label}>
            <text x={0} y={yy + 12} className="ov-axis ov-label">{r.label.length > 24 ? r.label.slice(0, 23) + "…" : r.label}</text>
            <rect x={r.value >= 0 ? zero : zero - w} y={yy} width={Math.max(w, 1.5)} height={14} rx={3}
              fill={r.value >= 0 ? POS : NEG} />
            <text x={r.value >= 0 ? zero + w + 4 : zero - w - 4} y={yy + 11} textAnchor={r.value >= 0 ? "start" : "end"}
              className="ov-axis">{compactINR(r.value)}</text>
          </g>
        );
      })}
    </svg>
  );
}

export function MonthHeatmap({ months, rows }: { months: string[]; rows: { algo: string; months: Record<string, number> }[] }) {
  if (!rows.length) return <div className="ov-empty">No monthly history yet.</div>;
  const max = Math.max(1, ...rows.flatMap((r) => months.map((m) => Math.abs(r.months[m] ?? 0))));
  const label = (m: string) => new Date(`${m}-01T00:00:00`).toLocaleString("en-IN", { month: "short" });
  return (
    <table className="ov-heat">
      <thead>
        <tr>
          <th />
          {months.map((m) => <th key={m}>{label(m)}</th>)}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.algo}>
            <td className="ov-heat-name">{r.algo}</td>
            {months.map((m) => {
              const v = r.months[m] ?? 0;
              const a = v === 0 ? 0 : 0.18 + 0.62 * Math.min(1, Math.abs(v) / max);
              const bg = v === 0 ? "transparent" : `color-mix(in srgb, ${v > 0 ? POS : NEG} ${Math.round(a * 100)}%, transparent)`;
              return <td key={m} style={{ background: bg }} title={`${r.algo} ${m}: ${compactINR(v)}`}>{v === 0 ? "·" : compactINR(v)}</td>;
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const DONUT = ["var(--pos)", "var(--accent)", "var(--warn)", "#a78bfa", "#38bdf8", "var(--text-faint)"];

export function Donut({ items }: { items: { label: string; value: number }[] }) {
  const pos = items.filter((i) => i.value > 0).sort((a, b) => b.value - a.value);
  const negs = items.filter((i) => i.value < 0);
  const total = pos.reduce((s, i) => s + i.value, 0);
  if (!total) return <div className="ov-empty">No profit booked this month yet.</div>;
  let off = 25;
  return (
    <div className="ov-donut">
      <svg viewBox="0 0 42 42" width={120} height={120} role="img"
        aria-label={"Share of this month's profit: " + pos.map((i) => `${i.label} ${Math.round((100 * i.value) / total)}%`).join(", ")}>
        {pos.map((i, k) => {
          const pct = (100 * i.value) / total;
          const el = <circle key={i.label} cx={21} cy={21} r={15.9} fill="none" stroke={DONUT[k % DONUT.length]} strokeWidth={6}
            strokeDasharray={`${pct} ${100 - pct}`} strokeDashoffset={off} />;
          off -= pct;
          return el;
        })}
      </svg>
      <div className="ov-legend">
        {pos.map((i, k) => (
          <div key={i.label}><span style={{ color: DONUT[k % DONUT.length] }}>■</span> {i.label} {Math.round((100 * i.value) / total)}%</div>
        ))}
        {negs.map((i) => <div key={i.label} className="neg">{i.label} {compactINR(i.value)}</div>)}
      </div>
    </div>
  );
}

export function Gauge({ pct, label, sub }: { pct: number | null; label: string; sub?: string }) {
  const p = pct == null ? 0 : Math.max(0, Math.min(1, pct));
  const color = p >= 0.75 ? NEG : p >= 0.4 ? "var(--warn)" : POS;
  const a = Math.PI * (1 - p);
  const ex = 60 + 48 * Math.cos(a);
  const ey = 58 - 48 * Math.sin(a);
  return (
    <div className="ov-gauge">
      <svg viewBox="0 0 120 66" width="100%" role="img" aria-label={`${label}: ${pct == null ? "no data" : Math.round(p * 100) + "%"}`}>
        <path d="M12 58 A48 48 0 0 1 108 58" fill="none" stroke="var(--border)" strokeWidth={9} strokeLinecap="round" />
        {p > 0 && <path d={`M12 58 A48 48 0 0 1 ${ex.toFixed(1)} ${ey.toFixed(1)}`} fill="none" stroke={color} strokeWidth={9} strokeLinecap="round" />}
        <text x={60} y={54} textAnchor="middle" className="ov-gauge-val">{pct == null ? "—" : `${Math.round(p * 100)}%`}</text>
      </svg>
      <div className="ov-gauge-label">{label}</div>
      {sub && <div className="ov-gauge-sub">{sub}</div>}
    </div>
  );
}
