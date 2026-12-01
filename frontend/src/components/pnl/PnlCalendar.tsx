import { useMemo, useState } from "react";
import type { DailyPnlEntry } from "@/api/types";
import { formatINR, pnlSign } from "@/lib/format";
import {
  dotClass,
  entriesInRange,
  formatDay,
  formatMonth,
  isWeekend,
  monthStart,
  monthsInRange,
  presetRange,
  sumPnl,
  toCsv,
  weekdayGrid,
  type DateRange,
  type RangePreset,
} from "@/lib/pnlCalendar";

const PRESETS: { key: RangePreset; label: string }[] = [
  { key: "week", label: "Week" },
  { key: "15d", label: "15 Days" },
  { key: "month", label: "Month" },
  { key: "3m", label: "3 Months" },
  { key: "year", label: "Year" },
  { key: "custom", label: "Custom" },
];

/** Month columns shown at minimum; spare ones are faded filler either side. */
const MIN_COLUMNS = 9;

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

function Month({
  month,
  range,
  byDate,
  maxAbs,
}: {
  month: string;
  range: DateRange;
  byDate: Map<string, DailyPnlEntry>;
  maxAbs: number;
}) {
  const days = [...byDate.values()].filter((r) => monthStart(r.date) === month);
  const total = sumPnl(days);
  return (
    <section className="pnl-month" aria-label={formatMonth(month)}>
      <h3 className={`pnl-month-name ${pnlSign(total)}`}>{formatMonth(month)}</h3>
      <div className="pnl-dots">
        {weekdayGrid(month)
          .flat()
          .map((day, i) => {
            if (!day) return <span key={i} />;
            if (day < range.start || day > range.end) return <span key={day} className="pnl-dot none" />;
            const entry = byDate.get(day);
            const tip = entry
              ? `${formatDay(day)}: ${formatINR(entry.pnl)} · ${entry.trade_count} trades`
              : `${formatDay(day)}: no data`;
            return <span key={day} className={`pnl-dot ${dotClass(entry, maxAbs)}`} title={tip} data-date={day} />;
          })}
      </div>
      <div className={`pnl-month-total ${pnlSign(total)}`}>{days.length ? formatINR(total) : "—"}</div>
    </section>
  );
}

function FillerMonth({ month }: { month: string }) {
  return (
    <section className="pnl-month filler" aria-hidden="true">
      <div className="pnl-dots">
        {weekdayGrid(month)
          .flat()
          .map((day, i) => (day ? <span key={i} className="pnl-dot none" /> : <span key={i} />))}
      </div>
    </section>
  );
}

export function PnlCalendar({ entries, today, name }: { entries: DailyPnlEntry[]; today: string; name: string }) {
  const [preset, setPreset] = useState<RangePreset>("3m");
  const [offset, setOffset] = useState(0);
  const [custom, setCustom] = useState<DateRange>(() => presetRange("3m", today));

  const range = preset === "custom" ? custom : presetRange(preset, today, offset);
  const shown = useMemo(
    () => entriesInRange(entries, { start: range.start, end: range.end }),
    [entries, range.start, range.end],
  );
  const byDate = new Map(shown.map((r) => [r.date, r]));
  const total = sumPnl(shown);
  const maxAbs = Math.max(0, ...shown.map((r) => Math.abs(r.pnl)));
  const weekendDays = shown.filter((r) => isWeekend(r.date) && r.pnl !== 0).length;

  const months = monthsInRange(range);
  const spare = Math.max(0, MIN_COLUMNS - months.length);
  const before = Math.floor(spare / 2);
  const fillerBefore = months.length ? Array.from({ length: before }, (_, i) => monthStart(months[0], i - before)) : [];
  const fillerAfter = months.length
    ? Array.from({ length: spare - before }, (_, i) => monthStart(months[months.length - 1], i + 1))
    : [];

  const choose = (key: RangePreset) => {
    if (key === "custom" && preset !== "custom") setCustom(range);
    setPreset(key);
    setOffset(0);
  };

  return (
    <div className="pnl-cal">
      <div className="pnl-cal-bar">
        <span className="pnl-cal-label">Date Range:</span>
        {PRESETS.map((p) => (
          <button
            key={p.key}
            className={`sm ${preset === p.key ? "active" : ""}`}
            aria-pressed={preset === p.key}
            onClick={() => choose(p.key)}
          >
            {p.label}
          </button>
        ))}
        <button
          className="sm pnl-download"
          disabled={shown.length === 0}
          onClick={() => download(`pnl_${name}_${range.start}_${range.end}.csv`, toCsv(shown))}
        >
          Download P/L statement
        </button>
      </div>

      {preset === "custom" && (
        <div className="toolbar">
          <div className="field">
            <label htmlFor="pnlFrom">From</label>
            <input
              id="pnlFrom"
              type="date"
              value={custom.start}
              max={custom.end}
              onChange={(e) => e.target.value && setCustom({ ...custom, start: e.target.value })}
            />
          </div>
          <div className="field">
            <label htmlFor="pnlTo">To</label>
            <input
              id="pnlTo"
              type="date"
              value={custom.end}
              min={custom.start}
              max={today}
              onChange={(e) => e.target.value && setCustom({ ...custom, end: e.target.value })}
            />
          </div>
        </div>
      )}

      <div className="pnl-summary">
        <div>
          <div className="pnl-summary-label">Realized P/L</div>
          <div className={`pnl-summary-value ${pnlSign(total)}`} data-testid="pnl-realized">
            {formatINR(total)}
          </div>
        </div>
        <div>
          <div className="pnl-summary-label">Total Charges</div>
          <div className="pnl-summary-value">—</div>
          <div className="pnl-summary-sub">Not recorded</div>
        </div>
        <div>
          <div className="pnl-summary-label">Net Realized P/L</div>
          <div className="pnl-summary-value">—</div>
          <div className="pnl-summary-sub">Needs charges</div>
        </div>
      </div>

      <div className="pnl-pager">
        <button
          className="sm ghost"
          aria-label="Previous period"
          disabled={preset === "custom"}
          onClick={() => setOffset(offset - 1)}
        >
          ‹
        </button>
        <span data-testid="pnl-range">
          {formatDay(range.start)} - {formatDay(range.end)}
        </span>
        <button
          className="sm ghost"
          aria-label="Next period"
          disabled={preset === "custom" || offset >= 0}
          onClick={() => setOffset(offset + 1)}
        >
          ›
        </button>
      </div>

      <div className="pnl-months-scroll">
        <div className="pnl-months">
          {fillerBefore.map((m) => (
            <FillerMonth key={m} month={m} />
          ))}
          {months.map((m) => (
            <Month key={m} month={m} range={range} byDate={byDate} maxAbs={maxAbs} />
          ))}
          {fillerAfter.map((m) => (
            <FillerMonth key={m} month={m} />
          ))}
        </div>
      </div>

      <div className="pnl-legend">
        <span className="pnl-dot loss l3" /> Loss
        <span className="pnl-dot gain l3" /> Profit
        <span className="pnl-dot none" /> No trades
        <span>Brighter = larger amount. Hover a day for details.</span>
        {weekendDays > 0 && <span>{weekendDays} weekend day(s) are in the totals but not in the grid.</span>}
      </div>

      {shown.length > 0 && (
        <details>
          <summary>Daily details ({shown.length} days)</summary>
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th>Date</th>
                  <th className="num">P&L</th>
                  <th className="num">Trades</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.date}>
                    <td>{r.date}</td>
                    <td className={`num ${pnlSign(r.pnl)}`}>{formatINR(r.pnl)}</td>
                    <td className="num">{r.trade_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </div>
  );
}
