/** Date-range and calendar maths for the P&L calendar. All dates are plain
 * "YYYY-MM-DD" strings handled in UTC, so no timezone can shift a day. */
import type { DailyPnlEntry } from "@/api/types";

export type RangePreset = "week" | "15d" | "month" | "3m" | "year" | "custom";
export interface DateRange {
  start: string;
  end: string;
}

const DAY_MS = 86_400_000;
const toDate = (s: string) => new Date(`${s}T00:00:00Z`);
const toStr = (d: Date) => d.toISOString().slice(0, 10);

export const addDays = (s: string, n: number) => toStr(new Date(toDate(s).getTime() + n * DAY_MS));

/** First day of the month `n` months away from the month containing `s`. */
export function monthStart(s: string, n = 0): string {
  const d = toDate(s);
  return toStr(new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, 1)));
}

const DAY_SPAN = { week: 7, "15d": 15 } as const;
const MONTH_SPAN = { month: 1, "3m": 3, year: 12 } as const;

/** Window for a preset. `offset` 0 ends today; -1 is the window before it. */
export function presetRange(preset: Exclude<RangePreset, "custom">, today: string, offset = 0): DateRange {
  if (preset === "week" || preset === "15d") {
    const span = DAY_SPAN[preset];
    const end = addDays(today, offset * span);
    return { start: addDays(end, 1 - span), end };
  }
  const span = MONTH_SPAN[preset];
  const lastMonth = monthStart(today, offset * span);
  const monthEnd = addDays(monthStart(lastMonth, 1), -1);
  return { start: monthStart(lastMonth, 1 - span), end: monthEnd < today ? monthEnd : today };
}

/** First day of every month touched by the range. */
export function monthsInRange({ start, end }: DateRange): string[] {
  const out: string[] = [];
  for (let m = monthStart(start); m <= end; m = monthStart(m, 1)) out.push(m);
  return out;
}

/** Monday-to-Friday grid for one month; null marks a cell outside the month. */
export function weekdayGrid(month: string): (string | null)[][] {
  const rows: (string | null)[][] = [];
  let row: (string | null)[] | null = null;
  const next = monthStart(month, 1);
  for (let day = month; day < next; day = addDays(day, 1)) {
    const dow = toDate(day).getUTCDay(); // 0 = Sunday
    if (dow === 0 || dow === 6) continue;
    if (!row || dow === 1) {
      row = [null, null, null, null, null];
      rows.push(row);
    }
    row[dow - 1] = day;
  }
  return rows;
}

export const isWeekend = (s: string) => [0, 6].includes(toDate(s).getUTCDay());

const MAX_CUSTOM_MONTHS = 60;

/** Why a hand-entered range can't be shown, or null if it can. A date input
 * reports years such as 0002 while one is still being typed, which would
 * otherwise draw thousands of months and crash the tab. */
export function rangeError({ start, end }: DateRange): string | null {
  if (!start || !end || start < "2000-01-01" || end < "2000-01-01") return "Enter both dates, from the year 2000 onwards.";
  if (start > end) return "The From date must not be after the To date.";
  if (end >= monthStart(start, MAX_CUSTOM_MONTHS)) return "Choose a range of 5 years or less.";
  return null;
}

export const entriesInRange = (list: DailyPnlEntry[], { start, end }: DateRange) =>
  list.filter((r) => r.date >= start && r.date <= end);

export const sumPnl = (list: DailyPnlEntry[]) => list.reduce((s, r) => s + r.pnl, 0);

/** Dot colour: profit/loss in three strengths relative to the largest day shown. */
export function dotClass(entry: DailyPnlEntry | undefined, maxAbs: number): string {
  if (!entry || (entry.pnl === 0 && entry.trade_count === 0)) return "none";
  if (entry.pnl === 0) return "flat";
  const ratio = maxAbs > 0 ? Math.abs(entry.pnl) / maxAbs : 0;
  const level = ratio > 2 / 3 ? 3 : ratio > 1 / 3 ? 2 : 1;
  return `${entry.pnl > 0 ? "gain" : "loss"} l${level}`;
}

export function formatDay(s: string): string {
  return new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" })
    .format(toDate(s))
    .replace("Sept", "Sep");
}

export function formatMonth(s: string): string {
  const d = toDate(s);
  const name = new Intl.DateTimeFormat("en-US", { month: "short", timeZone: "UTC" }).format(d);
  return `${name} ${String(d.getUTCFullYear()).slice(2)}`;
}

export function toCsv(list: DailyPnlEntry[]): string {
  const rows = [...list].sort((a, b) => a.date.localeCompare(b.date)).map((r) => `${r.date},${r.pnl},${r.trade_count}`);
  return ["date,pnl,trades", ...rows].join("\n") + "\n";
}
